"""What Louie can do on this Mac. A fixed list of safe actions - no free-form shell access.

Media tools only read files inside MEDIA_ROOT and always write NEW files into MEDIA_ROOT/completed.
"""
import datetime
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import config
import jobs
import neural_voice

log = logging.getLogger("louie.tools")

MEDIA_FOLDERS = ["raw", "reference", "completed"]
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff"}


class ToolError(Exception):
    """A problem to report back to Claude (and so to the user) rather than crash on."""


def _tool(name, description, properties, required=None):
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": False,
        },
    }


FILE_ARG = {
    "type": "string",
    "description": "File name (or part of it) inside the media 'raw' folder, or 'latest' for the newest matching file there.",
}

TOOLS = [
    _tool("open_app", "Open a Mac application by name, e.g. 'Safari', 'Adobe Photoshop 2026', 'DaVinci Resolve'.",
          {"name": {"type": "string"}}),
    _tool("open_website", "Open a web address (http or https) in the default browser.",
          {"url": {"type": "string"}}),
    _tool("set_volume", "Set the Mac's output volume.",
          {"level": {"type": "integer", "description": "0 to 100"}}),
    _tool("take_note", "Append a note to the user's Louie Notes file.",
          {"text": {"type": "string"}}),
    _tool("read_notes", "Read the most recent notes from the Louie Notes file.", {}),
    _tool("list_media", "List files in one media folder, newest first.",
          {"folder": {"type": "string", "enum": MEDIA_FOLDERS}}),
    _tool("open_media_folder", "Show a media folder in Finder.",
          {"folder": {"type": "string", "enum": MEDIA_FOLDERS}}),
    _tool("add_subtitles",
          "Transcribe a video's speech with whisper and add subtitles. Writes an .srt and a new video to 'completed'. Takes about as long as the video.",
          {"file": FILE_ARG,
           "burn_in": {"type": "boolean", "description": "true = always-visible captions (social media); false = switchable subtitle track"},
           "language": {"type": "string", "description": "Spoken language code like 'en' or 'tl', or 'auto'"}}),
    _tool("cut_silences", "Remove silent parts / dead air from a video automatically (auto-editor). Writes a new video to 'completed'.",
          {"file": FILE_ARG}),
    _tool("make_vertical", "Center-crop a video to 9:16 (1080x1920) for TikTok / Reels / Shorts. Writes a new video to 'completed'.",
          {"file": FILE_ARG}),
    _tool("compress_video", "Make a smaller copy of a video for sharing (H.264, max 1080p). Writes to 'completed'.",
          {"file": FILE_ARG}),
    _tool("remove_background", "Cut the subject out of a photo with AI, transparent background PNG. Writes to 'completed'.",
          {"file": FILE_ARG}),
    _tool("upscale_image", "Enlarge a photo with AI upscaling (Upscayl). Writes to 'completed'.",
          {"file": FILE_ARG, "scale": {"type": "integer", "enum": [2, 4]}}),
]


# ---------- helpers ----------

def _run(cmd, timeout=3600, cwd=None):
    log.info("run: %s", " ".join(map(str, cmd)))
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout, cwd=cwd)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout).strip().splitlines()[-3:]
        raise ToolError(f"{Path(str(cmd[0])).name} failed: {' '.join(tail)[:300]}")
    return r.stdout


def _media_root() -> Path:
    if not config.MEDIA_ROOT.is_dir():
        raise ToolError(f"The media folder isn't available at {config.MEDIA_ROOT}. Is the drive connected?")
    return config.MEDIA_ROOT


def _files(folder: str, exts=None):
    d = _media_root() / folder
    items = [p for p in d.iterdir() if p.is_file() and not p.name.startswith(".")]
    if exts:
        items = [p for p in items if p.suffix.lower() in exts]
    return sorted(items, key=lambda p: p.stat().st_mtime, reverse=True)


def _find(name: str, exts) -> Path:
    candidates = _files("raw", exts)
    kind = "video" if exts is VIDEO_EXT else "image"
    if not candidates:
        raise ToolError(f"There's no {kind} in the raw folder yet.")
    if name.strip().lower() in {"latest", "newest", "last", ""}:
        return candidates[0]
    q = name.strip().lower()
    for p in candidates:
        if p.name.lower() == q or p.stem.lower() == q:
            return p
    matches = [p for p in candidates if q in p.name.lower()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ToolError(f"Several files match '{name}': {', '.join(p.name for p in matches[:5])}. Which one?")
    raise ToolError(f"No {kind} named like '{name}' in raw. Files there: {', '.join(p.name for p in candidates[:8])}.")


def _out_path(src: Path, tag: str, ext: str | None = None) -> Path:
    out_dir = _media_root() / "completed"
    out_dir.mkdir(exist_ok=True)
    ext = ext or src.suffix
    out = out_dir / f"{src.stem}_{tag}{ext}"
    n = 2
    while out.exists():
        out = out_dir / f"{src.stem}_{tag}_{n}{ext}"
        n += 1
    return out


def _duration(path: Path) -> float:
    out = _run([config.FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], timeout=60)
    try:
        return float(out.strip())
    except ValueError:
        return 0.0


# ---------- tool implementations ----------

def get_time():
    return datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p")


def open_app(name):
    _run(["open", "-a", name], timeout=30)
    return f"Opened {name}."


def open_website(url):
    if urlparse(url).scheme not in {"http", "https"}:
        url = "https://" + url
    if urlparse(url).scheme not in {"http", "https"} or not urlparse(url).netloc:
        raise ToolError("That doesn't look like a web address.")
    _run(["open", url], timeout=30)
    return f"Opened {url}."


def set_volume(level):
    level = max(0, min(100, int(level)))
    _run(["osascript", "-e", f"set volume output volume {level}"], timeout=10)
    return f"Volume set to {level}%."


def take_note(text):
    config.NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    with config.NOTES_FILE.open("a", encoding="utf-8") as f:
        f.write(f"- {stamp}: {text}\n")
    return "Noted."


def read_notes():
    if not config.NOTES_FILE.exists():
        return "No notes yet."
    lines = config.NOTES_FILE.read_text(encoding="utf-8").strip().splitlines()
    return "\n".join(lines[-15:]) or "No notes yet."


def list_media(folder):
    items = _files(folder)
    if not items:
        return f"The {folder} folder is empty."
    return "\n".join(f"{p.name} ({p.stat().st_size / 1e6:.1f} MB)" for p in items[:30])


def open_media_folder(folder):
    _run(["open", _media_root() / folder], timeout=30)
    return f"Opened the {folder} folder."


def add_subtitles(file, burn_in, language):
    src = _find(file, VIDEO_EXT)
    lang = (language or "auto").strip() or "auto"
    whisper_model = config.HOME / "whisper-models" / "ggml-large-v3-turbo.bin"
    if not whisper_model.exists():
        whisper_model = config.WHISPER_MODEL
    srt_out = _out_path(src, "subtitles", ".srt")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        _run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
              "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", tmp / "audio.wav"])
        _run([config.WHISPER_CLI, "-m", whisper_model, "-l", lang, "-f", tmp / "audio.wav",
              "-osrt", "-of", tmp / "subs", "-ml", "42", "-sow", "-np", "-t", "8"])
        shutil.copy(tmp / "subs.srt", srt_out)
        if burn_in:
            if not Path(config.FFMPEG_FULL).exists():
                raise ToolError("Burned-in captions need ffmpeg-full, which isn't installed. The .srt file was saved.")
            video_out = _out_path(src, "captioned", ".mp4")
            style = ("FontName=Helvetica,FontSize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                     "BorderStyle=1,Outline=2,Shadow=0,MarginV=40")
            _run([config.FFMPEG_FULL, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                  "-vf", f"subtitles=filename=subs.srt:force_style='{style}'",
                  "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-c:a", "copy", video_out], cwd=tmp)
        else:
            video_out = _out_path(src, "subtitled", ".mp4")
            _run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-i", srt_out,
                  "-map", "0:v", "-map", "0:a?", "-map", "1", "-c", "copy", "-c:s", "mov_text",
                  "-metadata:s:s:0", f"language={lang if lang != 'auto' else 'und'}", video_out])
    return f"Done. Saved {video_out.name} and {srt_out.name} in completed."


def cut_silences(file):
    src = _find(file, VIDEO_EXT)
    out = _out_path(src, "tight")
    before = _duration(src)
    _run([config.AUTO_EDITOR, src, "--no-open", "-o", out])
    after = _duration(out)
    saved = f" It went from {before:.0f} to {after:.0f} seconds." if before and after else ""
    return f"Done. Saved {out.name} in completed.{saved}"


def make_vertical(file):
    src = _find(file, VIDEO_EXT)
    out = _out_path(src, "vertical", ".mp4")
    _run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
          "-vf", "crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=1080:1920,setsar=1",
          "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-c:a", "aac", "-b:a", "192k", out])
    return f"Done. Saved {out.name} in completed."


def compress_video(file):
    src = _find(file, VIDEO_EXT)
    out = _out_path(src, "small", ".mp4")
    _run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
          "-vf", "scale='min(1920,iw)':-2", "-c:v", "libx264", "-crf", "26", "-preset", "medium",
          "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out])
    mb_in, mb_out = src.stat().st_size / 1e6, out.stat().st_size / 1e6
    return f"Done. {out.name} is {mb_out:.0f} MB, down from {mb_in:.0f} MB."


def remove_background(file):
    src = _find(file, IMAGE_EXT)
    out = _out_path(src, "cutout", ".png")
    # u2net: small, permissively licensed model (fine for client work)
    _run([config.REMBG, "i", "-m", "u2net", src, out])
    return f"Done. Saved {out.name} in completed."


def upscale_image(file, scale):
    src = _find(file, IMAGE_EXT)
    scale = 4 if int(scale) == 4 else 2
    out = _out_path(src, f"x{scale}", ".png")
    _run([config.UPSCAYL_BIN, "-i", src, "-o", out, "-m", config.UPSCAYL_MODELS,
          "-n", "high-fidelity-4x", "-s", str(scale)])
    return f"Done. Saved {out.name} in completed."


def get_schedule(start_date, days):
    import schedule
    try:
        start = datetime.date.fromisoformat(start_date)
    except ValueError:
        raise ToolError("start_date must look like 2026-12-15.")
    days = max(1, min(int(days), 31))
    try:
        return schedule.get_schedule(start, days)
    except OSError:
        raise ToolError("I couldn't reach the schedule sheet. Check the internet connection.")


LEARN_VOICE = None  # set by the app: starts the "learn my voice" setup


def learn_my_voice():
    if LEARN_VOICE is None:
        return "Voice setup isn't available right now."
    LEARN_VOICE()
    return ("Voice setup will start right after this reply: I'll read five sentences and the user repeats "
            "each one after the chime. Tell them that in one short sentence.")


def hand_to_claude_code(task):
    return jobs.manager.start(task)


def check_claude_jobs():
    return jobs.manager.status()


TOOLS += [
    _tool("hand_to_claude_code",
          "Hand a big, multi-step media job to Claude Code, which works in the background for minutes using "
          "the user's installed video/photo skills (e.g. edit raw footage into a reel, make a slideshow or motion "
          "graphics video, batch-edit or color-grade photos, anything the other tools can't do). It works only in "
          "the media folder and saves new files to 'completed'. It can also work in DaVinci Resolve Studio: make projects "
          "and timelines from raw clips, cut, grade, add titles and render. Write the task as a clear, complete instruction "
          "including file names and the desired result. Only call this after the user has confirmed the task.",
          {"task": {"type": "string"}}),
    _tool("check_claude_jobs", "Report the status of jobs handed to Claude Code.", {}),
    _tool("get_schedule",
          "The user's work schedule (bookings and shoots) from their "
          "Google Sheet, read live. Includes their own shoots plus shoots not yet assigned to anyone. Use for any "
          "question about their schedule, shoots, bookings or what's on today, tomorrow or this week. When you answer, "
          "give times and places briefly; mention unassigned shoots separately.",
          {"start_date": {"type": "string", "description": "First day, YYYY-MM-DD"},
           "days": {"type": "integer", "description": "How many days to cover, 1 for a single day, 7 for a week"}}),
    _tool("learn_my_voice", "Start the one-minute setup where Louie learns the user's voice, so he only answers them. "
          "Use when the user asks to learn, train, record or redo their voice.", {}),
]

# ---------- email (Apple Mail) ----------
import mail_tools


def _mail(fn):
    def call(**kw):
        try:
            return fn(**kw)
        except mail_tools.MailError as e:
            raise ToolError(str(e))
    return call


check_email = _mail(mail_tools.check_email)
read_email = _mail(mail_tools.read_email)
draft_email = _mail(mail_tools.draft_email)
send_email = _mail(mail_tools.send_email)
open_draft_in_mail = _mail(mail_tools.open_draft_in_mail)
inbox_overview = _mail(mail_tools.inbox_overview)
list_folders = _mail(mail_tools.list_folders)
plan_sort = _mail(mail_tools.plan_sort)
apply_sort = _mail(mail_tools.apply_sort)

TOOLS += [
    _tool("check_email",
          "List emails in the user's inbox (newest first) with an id, date, sender and subject. Use for 'any new "
          "emails?', 'did X email me?', 'find the email about Y'.",
          {"count": {"type": "integer", "description": "How many to list, 1-20"},
           "unread_only": {"type": "boolean"},
           "search": {"type": "string", "description": "Words to look for in the sender or subject, or '' for all"}}),
    _tool("read_email", "Read one email's full text, by the id from check_email. Marks it as read.",
          {"email_id": {"type": "integer"}}),
    _tool("draft_email",
          "Write an email draft (not sent). Use full email addresses; for a reply, use the original sender's address "
          "and 'Re: <subject>'. Afterwards read the draft back and ask whether to send it.",
          {"to": {"type": "string", "description": "One or more email addresses, comma separated"},
           "subject": {"type": "string"}, "body": {"type": "string"}}),
    _tool("send_email",
          "Send a draft made with draft_email. Only after the user clearly said yes to that exact draft in their "
          "latest message.", {"draft_id": {"type": "integer"}}),
    _tool("open_draft_in_mail", "Open a draft in the Mail app so the user can edit or send it themselves.",
          {"draft_id": {"type": "integer"}}),
    _tool("inbox_overview",
          "Summarise who fills the inbox: the most frequent senders among the newest emails, plus the user's folders. "
          "Use first when the user asks to organise, sort or clean up their email.",
          {"how_many": {"type": "integer", "description": "How many of the newest inbox emails to look at, 20-500"}}),
    _tool("list_folders", "List the user's email folders (Gmail labels).", {}),
    _tool("plan_sort",
          "Plan moving inbox emails into a folder (nothing moves yet). Match by sender (address or name, comma "
          "separated) and/or subject words. Prefer the user's existing folders. Make one plan per folder, then tell "
          "the user all plans with counts and ask once whether to go ahead.",
          {"folder": {"type": "string"},
           "senders": {"type": "string", "description": "Comma separated sender addresses or names, or ''"},
           "subject_words": {"type": "string", "description": "Comma separated words in the subject, or ''"},
           "how_many": {"type": "integer", "description": "How many of the newest inbox emails to check, 20-500"}}),
    _tool("apply_sort",
          "Carry out a sorting plan from plan_sort: the emails leave the inbox and go into the folder (never deleted). "
          "Only after the user clearly said yes in their latest message. Takes about 20-60 seconds per plan.",
          {"plan_id": {"type": "integer"}}),
]
# ---------- folders (Desktop, Downloads, Documents, external drive) ----------
import file_tools


def _files(fn):
    def call(**kw):
        try:
            return fn(**kw)
        except file_tools.FileError as e:
            raise ToolError(str(e))
    return call


folder_overview = _files(file_tools.folder_overview)
plan_organize = _files(file_tools.plan_organize)
apply_organize = _files(file_tools.apply_organize)
undo_organize = _files(file_tools.undo_organize)

TOOLS += [
    _tool("folder_overview",
          "List what's at the top level of one of the user's folders (name, kind, size, date). Folder can be "
          "'Desktop', 'Downloads', 'Documents', the name of the external drive, or the name of a folder inside "
          "them. Use first whenever the user asks to organise, tidy or sort a folder.",
          {"folder": {"type": "string"}}),
    _tool("plan_organize",
          "Plan tidying ONE folder (nothing changes yet): move its top-level items into subfolders of that same "
          "folder and/or give single items a clean name. Each move lists exact item names or a pattern like "
          "'Screenshot*' or '*.dmg', a destination subfolder ('' to stay put) and optionally a new name (only "
          "for a single item; the extension is kept). Prefer folders that already exist there.",
          {"folder": {"type": "string"},
           "moves": {"type": "array", "items": {"type": "object", "properties": {
               "items": {"type": "array", "items": {"type": "string"}},
               "pattern": {"type": "string"},
               "to": {"type": "string"},
               "rename": {"type": "string"}}}}}),
    _tool("apply_organize",
          "Carry out a plan from plan_organize. Only after the user clearly said yes in their latest message.",
          {"plan_id": {"type": "integer"}}),
    _tool("undo_organize", "Put back everything the last applied folder plan moved or renamed.", {}),
]
for _t in TOOLS[-4:]:
    _t["strict"] = False
for _t in TOOLS[-13:-4]:          # the API allows at most 20 strict tools; the email tools don't need strict mode
    _t["strict"] = False

# ---------- system check and full-screen view ----------
SYSTEM_CHECK = None   # set by the app: runs the check and returns the results as text
FULL_SCREEN = None    # set by the app: opens or closes the full-screen view


def system_check():
    return SYSTEM_CHECK() if SYSTEM_CHECK else "The system check isn't available right now."


CHANGE_VOICE = None   # set by the app: switches Louie's own speaking voice


def change_voice(name):
    if CHANGE_VOICE is None or name not in neural_voice.VOICES:
        return "That voice isn't available."
    CHANGE_VOICE(name)
    return f"Louie's voice is now {name}, for good. Confirm in a few words; your reply is spoken in the new voice."


def full_screen_view(show):
    if FULL_SCREEN is None:
        return "The full-screen view isn't available right now."
    FULL_SCREEN(bool(show))
    return "Opened." if show else "Closed."


TOOLS += [
    _tool("system_check",
          "Test everything Louie depends on (Claude sign-in, voice credits, microphone, Mail, shoot sheet, iPhone link, "
          "drive, media tools, storage, recent errors) and return each result. Use when the user asks whether Louie is "
          "working properly or why something isn't working. Say only how many passed and what needs attention.", {}),
    _tool("full_screen_view",
          "Open (show=true) or close (show=false) Louie's own full-screen interface with the big orb, clock, weather "
          "and shoots. Use for 'go full screen', 'open your interface', 'command centre', 'close the full screen'.",
          {"show": {"type": "boolean"}}),
    _tool("change_voice", "Change Louie's own speaking voice, permanently. Options: "
          + ", ".join(f"{n} ({v[4]})" for n, v in neural_voice.VOICES.items()) + ".",
          {"name": {"type": "string", "enum": list(neural_voice.VOICES)}}),
]
for _t in TOOLS[-3:]:
    _t["strict"] = False

HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
SLOW_TOOLS = {"add_subtitles", "cut_silences", "make_vertical", "compress_video", "remove_background", "upscale_image"}


def run_tool(name: str, args: dict) -> tuple[str, bool]:
    """Returns (result_text, is_error)."""
    fn = HANDLERS.get(name)
    if fn is None:
        return f"Unknown tool {name}.", True
    try:
        return fn(**args), False
    except ToolError as e:
        return str(e), True
    except subprocess.TimeoutExpired:
        return "That took too long and was stopped.", True
    except Exception as e:  # report, don't crash the assistant
        log.exception("tool %s failed", name)
        return f"Something went wrong: {e}", True

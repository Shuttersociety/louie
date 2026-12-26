"""Big jobs handed to Claude Code (your Claude subscription), run in the background.

Claude Code works only inside the media folder, may only run media tools (ffmpeg, whisper,
ImageMagick, ...), gets no connectors (so no paid services like Higgsfield), and must save new
files to completed/ without touching raw/. When a job ends, Louie announces the result."""
import json
import logging
import subprocess
import threading
import time
from typing import Callable

import config

log = logging.getLogger("louie.jobs")

ALLOWED_TOOLS = [
    "Read", "Write", "Edit", "Glob", "Grep", "Skill",
    *(f"Bash({cmd}:*)" for cmd in [
        "ffmpeg", "ffprobe", str(config.FFMPEG_FULL), "whisper-cli", "magick", "vips", "auto-editor",
        "scenedetect", "rembg", "mediainfo", "exiftool", "gifski", "sox", "pngquant", "jpegoptim",
        "npx hyperframes", "npx remotion", "ls", "mkdir", "cp", "mv", "file", "du",
    ]),
    "mcp__davinci-resolve",          # DaVinci Resolve only; no other connectors are loaded
]
RESOLVE_MCP = config.Path(__file__).with_name("resolve_mcp.json")     # optional: copy resolve_mcp.example.json
DENIED_TOOLS = ["WebFetch", "WebSearch", "Bash(rm:*)", "Bash(curl:*)", "Bash(sudo:*)"]

RULES = """You are doing a media job for Louie, the user's voice assistant, on the user's behalf.
- Work only inside the current folder (the user's media folder): raw/ holds their originals, reference/ holds examples, completed/ is for finished work.
- Never modify, move or delete anything in raw/ or reference/. Save every result as a NEW file in completed/ with a clear name; never overwrite.
- Don't use paid or online services; use the local tools and skills on this Mac.
- If the request is ambiguous, make the most sensible choice rather than stopping.
- DaVinci Resolve (Studio) is available through the davinci-resolve tools. Use it when the user mentions Resolve/DaVinci or wants a project, timeline, grade or render there. Import media from raw/ (importing doesn't change the files). Create NEW projects or timelines with clear names; never delete or overwrite the user's existing projects, timelines, clips or render presets, and save the project when done. Renders go to completed/.
- Your final reply is read aloud: one or two plain sentences saying what you made and the new file name(s). No markdown."""


class Job:
    def __init__(self, number: int, task: str):
        self.number, self.task = number, task
        self.started = time.time()
        self.done = False
        self.result = ""
        self.ok = False


class JobManager:
    def __init__(self):
        self.announce: Callable[[str], None] = lambda text: None
        self.jobs: list[Job] = []
        self._lock = threading.Lock()

    def start(self, task: str) -> str:
        task = task.strip()
        if not task:
            return "No task given."
        if not config.CLAUDE_CODE_BIN.exists():
            return "Claude Code isn't installed on this Mac."
        with self._lock:
            running = [j for j in self.jobs if not j.done]
            if running:
                return f"Job {running[0].number} is still running; only one big job at a time. Ask me to check on it."
            job = Job(len(self.jobs) + 1, task)
            self.jobs.append(job)
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return f"Started job {job.number} in Claude Code. It runs in the background; I'll announce when it's done."

    def status(self) -> str:
        with self._lock:
            jobs = list(self.jobs)
        if not jobs:
            return "No Claude Code jobs yet."
        lines = []
        for j in jobs[-3:]:
            mins = int((time.time() - j.started) / 60)
            state = ("finished: " + j.result) if j.done else f"still running ({mins} min so far)"
            lines.append(f"Job {j.number} ({j.task[:80]}): {state}")
        return "\n".join(lines)

    def _run(self, job: Job):
        cmd = [str(config.CLAUDE_CODE_BIN), "-p", job.task,
               "--output-format", "json",
               "--permission-mode", "acceptEdits",
               "--allowedTools", *ALLOWED_TOOLS,
               "--disallowedTools", *DENIED_TOOLS,
               *(["--mcp-config", str(RESOLVE_MCP)] if RESOLVE_MCP.exists() else []),
               "--strict-mcp-config",          # only the DaVinci Resolve connector, nothing else
               "--append-system-prompt", RULES]
        log.info("job %s start: %s", job.number, job.task)
        try:
            proc = subprocess.run(cmd, cwd=config.MEDIA_ROOT, capture_output=True, text=True,
                                  timeout=config.CLAUDE_JOB_TIMEOUT_S)
            data = json.loads(proc.stdout or "{}")
            text = str(data.get("result", "")).strip()
            if proc.returncode == 0 and not data.get("is_error"):
                job.ok, job.result = True, text or "It finished."
            else:
                err = text or proc.stderr.strip()[-300:] or "unknown error"
                if "login" in err.lower() or "auth" in err.lower():
                    err = "Claude Code isn't signed in. Run 'claude auth login' in Terminal."
                job.result = f"It failed: {err}"
        except subprocess.TimeoutExpired:
            job.result = "It ran too long and was stopped."
        except Exception as e:  # never kill Louie over a job
            log.exception("job %s crashed", job.number)
            job.result = f"It failed: {e}"
        job.done = True
        log.info("job %s end (%s): %s", job.number, "ok" if job.ok else "failed", job.result[:300])
        name = config.USER_NAME.capitalize()
        self.announce(f"{name}, Claude Code finished job {job.number}. {job.result}" if job.ok
                      else f"{name}, job {job.number} didn't work out. {job.result}")


manager = JobManager()

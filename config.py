"""Settings for Louie. Don't put personal things in here: copy config_local.example.py to config_local.py and
change them there. That file wins over this one and is never uploaded to GitHub."""
from pathlib import Path

HOME = Path.home()

# --- Brain (Claude API) ---
USER_NAME = "sir"          # what Louie calls you, e.g. "sir", "Alex", "boss"
MODEL = "claude-sonnet-5-5"   # fast everyday replies
EFFORT = "low"            # low = fast spoken replies; raise to "medium" for harder tasks
MAX_TOKENS = 16000
HISTORY_IDLE_RESET_S = 600  # forget the conversation after 10 min of silence

# --- Voice in ---
SAMPLE_RATE = 16000
MIC_NAME = "MacBook"   # preferred microphone (part of its name) until you pick one in the menu. "" = the Mac's default
# Wake word: any of these names wakes Louie (whisper often writes it as "Louis" or "Lewis")
WAKE_PATTERN = r"\b(lou+ie|louis|louise|lewis|lewie|lewy|luis|luie|looie|looey|louey)\b"
WAKE_WHISPER_MODEL = HOME / "whisper-models" / "ggml-base.bin"   # fast model for spotting the name
WAKE_END_SILENCE_S = 0.6  # a pause this long ends a burst of speech to check
WAKE_MAX_BURST_S = 8      # check at most this much speech at once
SILENCE_RMS = 90          # audio level counted as silence (int16 RMS). MacBook built-in mic: room noise ~36-48, voice ~70-170+. Other mics often need 180-350
SILENCE_AFTER_SPEECH_S = 1.4   # how long you can pause in the middle of a request
CHIME_SETTLE_S = 0.25     # wait this long after the chime before listening
MAX_UTTERANCE_S = 20
WAIT_FOR_REQUEST_S = 8    # after his name, how long he waits for you to start talking
FOLLOW_UP_S = 0           # seconds to keep listening for a follow-up without "Louie" after each answer (0 = off)
WHISPER_CLI = "/opt/homebrew/bin/whisper-cli"
WHISPER_MODEL = HOME / "whisper-models" / "ggml-small.bin"
WHISPER_LANGUAGE = "en"   # the language you speak to him in, or "auto"

# --- Voice out ---
DEFAULT_VOICE = "ai:Sentinel"   # Louie's voice unless you pick another in his menu (Voice); names are in neural_voice.py
TTS_VOICE = "Daniel"     # the Mac voice used as a fallback (see: say -v "?")
TTS_RATE = 190            # words per minute
# Custom voice (ElevenLabs). Leave ELEVENLABS_VOICE_ID empty to use the Mac voice above.
# The API key goes in the file below (one line), never in this file. If ElevenLabs fails, Louie uses the Mac voice.
ELEVENLABS_VOICE_ID = ""
ELEVENLABS_MODEL = "eleven_flash_v2_5"
ELEVENLABS_SETTINGS = None
ELEVENLABS_KEY_FILE = HOME / "Library" / "Application Support" / "Louie" / "elevenlabs_key.txt"

# --- Your files and tools ---
MEDIA_ROOT = HOME / "Movies" / "Louie"     # holds raw/, reference/ and completed/; can be on an external drive
EXTERNAL_DRIVE = ""       # an external drive he may tidy up, e.g. "/Volumes/My Drive" ("" = none)
NOTES_FILE = HOME / "Documents" / "Louie Notes.md"
FFMPEG = "/opt/homebrew/bin/ffmpeg"
FFMPEG_FULL = "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"   # has the subtitles filter
FFPROBE = "/opt/homebrew/bin/ffprobe"
AUTO_EDITOR = HOME / ".local" / "bin" / "auto-editor"
REMBG = HOME / ".local" / "bin" / "rembg"
UPSCAYL_BIN = Path("/Applications/Upscayl.app/Contents/Resources/bin/upscayl-bin")
UPSCAYL_MODELS = Path("/Applications/Upscayl.app/Contents/Resources/models")
LOG_FILE = HOME / "Library" / "Logs" / "louie.log"

# --- Claude Code (big jobs, uses your Claude subscription) ---
CLAUDE_CODE_BIN = HOME / ".local" / "bin" / "claude"
CLAUDE_JOB_TIMEOUT_S = 45 * 60   # stop a job that runs longer than this

# --- Voice recognition (only answer your voice) ---
VOICE_ID_ENABLED = True       # menu: "Only answer my voice"; has no effect until you use "Learn my voice…"
VOICE_MATCH_THRESHOLD = 0.42  # 0-1: raise if others get through, lower if he ignores you
VOICE_MODEL = Path(__file__).with_name("models") / "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
VOICEPRINT_FILE = HOME / "Library" / "Application Support" / "Louie" / "voiceprint.npy"

# --- Your schedule (Google Sheet, read through its share link; the README has the columns) ---
SCHEDULE_SHEET_ID = ""     # the long code in the sheet's address; "" = no schedule
SCHEDULE_PERSON = "Alex"   # your name in the Photographer column
SCHEDULE_PROPERTY_TAB = "Requests"
SCHEDULE_MARKETING_TAB = "My shoots"
SCHEDULE_CACHE_S = 120                           # re-read the sheet at most every 2 minutes

# --- iPhone (Siri Shortcut over Tailscale) ---
REMOTE_ENABLED = True    # lets the iPhone shortcut talk to this Mac (only over your own Tailscale network)
REMOTE_PORT = 8765
REMOTE_KEY_FILE = HOME / "Library" / "Application Support" / "Louie" / "iphone_key.txt"
TAILSCALE_BIN = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
KEEP_AWAKE = True        # stop the Mac from sleeping while Louie runs (the screen can still sleep)

# --- Startup greeting ---
GREET_ON_START = True     # say hello once after your Mac starts (not on every restart of Louie)

# --- HUD window ---
HUD_ON_START = True   # open the HUD when Louie starts (toggle any time from the menu)
HUD_NAME = "there"   # the name on screen when he greets you
HUD_SCREEN = "main"   # open the HUD on the main display; "" = let macOS choose
HUD_ON_TOP = True     # keep it floating above other windows
HUD_NOTCH = True   # small Louie hanging under the MacBook's camera notch (False = free-floating)
HUD_FLY_AFTER_S = 30  # fly around the screen after this many seconds without mouse/keyboard input (0 = never)
HUD_FLY_SPEED = 420   # how fast he flies around, in points per second

# --- Full-screen view (menu: Full screen view, or "Louie, go full screen") ---
CORE_ON_START = True        # the default interface: opens every time Louie starts (False = only the small orb)
HUD_MODE = "orb"            # what shows when the full-screen view is closed, unless you pick another in the menu: "orb", "notch" or "float"
CORE_OPEN_ON_CHECK = True   # "Louie, system check" opens it by itself
CHECK_SOUNDS = True         # futuristic sounds while the system check lists its results
CHECK_SOUNDS_VOLUME = 0.5   # 0 = silent, 1 = full
CHECK_GAP_S = 0.6           # seconds of quiet between "System check." and the sounds
CORE_PLACE, CORE_LAT, CORE_LON = "London", 51.5072, -0.1276   # for the weather

# Jokes: now and then Louie tells a short Filipino joke in Tagalog (menu: "Tagalog jokes now and then")
JOKES_ENABLED = False
JOKE_EVERY_MIN = (45, 90)    # a random gap between jokes, in minutes
JOKE_QUIET_HOURS = (23, 8)   # no jokes from 11 pm to 8 am

# --- Your own settings win ---
try:
    from config_local import *   # noqa: F401,F403
except ImportError:
    pass

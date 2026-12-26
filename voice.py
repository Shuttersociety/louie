"""Voice in and out: wake word, recording, speech-to-text (whisper-cpp), text-to-speech (macOS say)."""
import logging
import re
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

import config
import neural_voice

log = logging.getLogger("louie.voice")

CHUNK = 1280  # 80 ms at 16 kHz
WAKE_HINT = "The assistant is called Louie."  # helps whisper spell the name


class WakeWord:
    """Spots "Hey Louie". No ready-made model exists for that name, so this listens for
    short bursts of speech and checks them with a fast whisper model. It only does work
    while someone is talking. Anything said after the name in the same breath
    ("Hey Louie, what time is it?") is kept in .command so you don't have to repeat it."""

    def __init__(self):
        self.pattern = re.compile(config.WAKE_PATTERN, re.IGNORECASE)
        self.command = ""
        self.last_audio: np.ndarray | None = None  # the burst that woke Louie (for voice recognition)
        self.reset()

    def reset(self):
        self.preroll: list[np.ndarray] = []
        self.burst: list[np.ndarray] = []
        self.quiet = 0

    def heard(self, frame: np.ndarray) -> bool:
        fps = config.SAMPLE_RATE / CHUNK
        loud = rms(frame) > config.SILENCE_RMS
        if not self.burst:
            self.preroll = (self.preroll + [frame])[-int(0.3 * fps):]
            if loud:
                self.burst, self.quiet = self.preroll[:], 0
            return False
        self.burst.append(frame)
        self.quiet = 0 if loud else self.quiet + 1
        too_long = len(self.burst) >= config.WAKE_MAX_BURST_S * fps
        if self.quiet < config.WAKE_END_SILENCE_S * fps and not too_long:
            return False
        audio = np.concatenate(self.burst)
        self.reset()
        return self._check(audio)

    def _check(self, audio: np.ndarray) -> bool:
        if audio.size < config.SAMPLE_RATE * 0.4:
            return False
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "burst.wav"
            save_wav(audio, wav)
            try:
                quick = transcribe_file(wav, config.WAKE_WHISPER_MODEL, "en", prompt=WAKE_HINT)
            except Exception:
                log.exception("wake check failed")
                return False
            if not called_me(quick):
                if self.pattern.search(quick):
                    log.info("heard my name, but not talking to me: %r", quick[:80])
                    return False
                if re.match(r"\W*(hey|hi|okay|ok)\b", quick, re.I) and len(quick.split()) <= 5:
                    log.info("heard %r, not my name", quick)       # helps to add how the name gets misheard
                return False
            log.info("wake: %r", quick)
            self.last_audio = audio
            # Re-read with the main model (handles Tagalog too) to get what came after the name.
            self.command = ""
            if audio.size > config.SAMPLE_RATE * 1.5:
                try:
                    full = transcribe_file(wav, config.WHISPER_MODEL, config.WHISPER_LANGUAGE, prompt=WAKE_HINT)
                except Exception:
                    full = quick
                m = self.pattern.search(full)
                rest = full[m.end():] if m else ""
                rest = rest.strip(" ,.!?-")
                if len(rest.split()) >= 2:
                    self.command = rest
        return True


MIC_FILE = Path.home() / "Library" / "Application Support" / "Louie" / "mic.txt"   # your favourite, set from the menu


def favourite_mic() -> str:
    """The microphone picked in Louie's menu ("" = whatever the Mac uses)."""
    try:
        return MIC_FILE.read_text().strip()
    except OSError:
        return getattr(config, "MIC_NAME", "")


def choose_mic(names: list[str], favourite: str, on_hold=()) -> str | None:
    """Which connected microphone to use: the favourite; while it's away the MacBook's own; None = the Mac's default."""
    if not favourite:
        return None
    for want in (favourite, getattr(config, "MIC_NAME", ""), "MacBook"):
        for name in names:
            if want and want.lower() in name.lower() and name not in on_hold:
                return name
    if on_hold:                       # those don't work right now: any other real microphone will do
        made_up = re.compile(r"teams|zoom|blackhole|loopback|soundflower|virtual|aggregate|resolve|obs", re.I)
        return next((n for n in names if n not in on_hold and not made_up.search(n)), None)
    return None


def connected_mics() -> list[str] | None:
    """Names of the microphones connected right now. Asks macOS, so the open microphone isn't disturbed."""
    import json
    try:
        out = subprocess.run(["/usr/sbin/system_profiler", "SPAudioDataType", "-json"],
                             capture_output=True, text=True, timeout=20).stdout
        return [d["_name"] for group in json.loads(out)["SPAudioDataType"] for d in group.get("_items", [])
                if d.get("coreaudio_device_input")]
    except Exception:
        return None


class Microphone:
    """Your favourite microphone (or a stand-in while it's away), read in 80 ms frames.

    A stand-in is only temporary: as soon as the favourite is connected again, follow() goes back to it.

    Self-healing: if no audio arrives for MIC_STALL_S (AirPods disconnected or switched to another
    device, mic changed, Mac woke from sleep...), it reconnects to whatever microphone is current,
    and keeps retrying while there is none."""

    MIC_STALL_S = 2.0
    _stalled = 0.0

    def __init__(self):
        self.on_level = None   # optional callback(rms) for the HUD
        self.on_status = None  # optional callback(text) while the mic is missing
        self.stream = None
        self.name = ""                    # the microphone in use
        self.names: list[str] = []        # the ones connected
        self.changed = threading.Event()  # tells the menu to update
        self._look = threading.Event()    # look for a better microphone now
        self._better = False
        self._hold: dict[str, float] = {} # microphones that wouldn't work, and until when to leave them alone
        self.silent = False               # connected, but sends nothing at all (a MacBook with its lid closed)
        self._zeros = 0
        self._open()
        threading.Thread(target=self._watch, daemon=True).start()

    def _open(self):
        import sounddevice as sd
        if self.stream is not None:
            try:
                self.stream.abort()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        sd._terminate()   # re-scan devices so a newly connected mic is found
        sd._initialize()
        inputs = {}
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                inputs.setdefault(d["name"], i)
        chosen = choose_mic(list(inputs), favourite_mic(), self._held())
        device = inputs.get(chosen)   # None = the Mac's default input
        try:
            self.stream = sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16", blocksize=CHUNK, device=device)
            self.stream.start()
        except Exception:
            self._leave_alone(chosen)
            raise
        self.name = chosen or sd.query_devices(sd.default.device[0])["name"]
        self.names = list(inputs)
        self._better = False
        self._zeros, self.silent = 0, False
        self.changed.set()
        log.info("microphone connected: %s", self.name)

    def _held(self) -> list[str]:
        return [n for n, until in list(self._hold.items()) if time.time() < until]

    def _hush(self, frame):
        """The MacBook's own microphone always hears a little noise, so exact zeros for 3 seconds mean it's switched
        off. Other microphones (an iPhone, AirPods) filter noise and send zeros between words: that's normal."""
        if frame.any() or "macbook" not in self.name.lower():
            self._zeros = 0
            if self.silent:
                self.silent = False
                log.info("microphone %s hears again", self.name)
            return
        self._zeros += 1
        if self.silent and self._zeros % int(300 * config.SAMPLE_RATE / CHUNK) == 0:   # still nothing: see if another one is back
            self._hold.clear()
            self._zeros = int(3 * config.SAMPLE_RATE / CHUNK) - 1
            self.silent = False
            return
        if self._zeros == int(3 * config.SAMPLE_RATE / CHUNK):
            other = choose_mic(self.names, favourite_mic(), self._held() + [self.name])
            log.warning("microphone %s sends only silence (lid closed?)%s", self.name, f"; moving to {other}" if other else "")
            if other:
                self._leave_alone(self.name, 600)
                self._better = True               # follow() changes over before the next request
                self._zeros = 0
            else:
                self.silent = True

    def _leave_alone(self, name, seconds=180):
        """This one failed: use another for a few minutes, then try it again."""
        if name:
            log.warning("microphone %s isn't working; using another one for now", name)
            self._hold[name] = time.time() + seconds

    def _watch(self):
        """Every few seconds: is a better microphone (your favourite) connected than the one in use?"""
        while True:
            asked = self._look.wait(12)
            self._look.clear()
            names = connected_mics()
            if names is None:
                self._better = self._better or asked      # can't tell: just reopen when the menu asks
                continue
            if set(names) != set(self.names):
                self.names = names
                self.changed.set()
            best = choose_mic(names, favourite_mic(), self._held())
            self._better = asked if best is None else best != self.name

    def picked(self):
        """The favourite was changed in the menu."""
        self._hold.clear()
        self._look.set()

    def follow(self):
        """Move to the better microphone if there is one. Called only between requests, never mid-sentence."""
        if self._better:
            log.info("changing microphone (was %s)", self.name)
            self._reconnect()

    def _reconnect(self):
        missing_said = False
        while True:
            try:
                self._open()
                if missing_said and self.on_status:
                    self.on_status("")  # back to normal
                return
            except Exception as e:
                if not missing_said:
                    log.warning("no usable microphone (%s); retrying", e)
                    if self.on_status:
                        self.on_status("No microphone: reconnect your AirPods or mic")
                    missing_said = True
                time.sleep(2)

    def read(self) -> np.ndarray:
        waited = 0.0
        while True:
            try:
                if self.stream.read_available >= CHUNK:
                    break
            except Exception:
                waited = self.MIC_STALL_S  # stream broke: reconnect now
            if waited >= self.MIC_STALL_S:
                log.warning("microphone stopped sending audio; reconnecting")
                if time.time() - self._stalled < 30 and len(self.names) > 1:   # twice in a row: try another
                    self._leave_alone(self.name)
                self._stalled = time.time()
                self._reconnect()
                waited = 0.0
                continue
            time.sleep(0.01)
            waited += 0.01
        data, _overflowed = self.stream.read(CHUNK)
        frame = data[:, 0].copy()
        self._hush(frame)
        if self.on_level:
            self.on_level(rms(frame))
        return frame

    def piled_up(self) -> list:
        """The audio that came in while Louie was thinking, to use instead of throwing it away."""
        out = []
        try:
            while self.stream.read_available >= CHUNK:
                out.append(self.stream.read(CHUNK)[0][:, 0].copy())
        except Exception:
            pass
        return out

    def drain(self):
        """Throw away audio that piled up (e.g. while Louie was talking)."""
        try:
            while self.stream.read_available >= CHUNK:
                self.stream.read(CHUNK)
        except Exception:
            pass

    def close(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


def rms(frame: np.ndarray) -> float:
    return float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))


def record_utterance(mic: Microphone, stop: threading.Event | None = None, wait_s: float = 5, already: list | None = None) -> np.ndarray:
    """Record until the speaker goes quiet (or the time limit). Returns int16 audio.
    `already` is audio heard just before this. A short noise (the chime, a click) doesn't count as speech:
    it takes about a third of a second of sound. Softly spoken word endings don't count as silence."""
    levels, quiet_frames, speaking, room = [], 0, False, 45.0
    frames = list(already or [])
    waiting = [rms(f) for f in frames]
    frames_per_s = config.SAMPLE_RATE / CHUNK
    max_frames = int(config.MAX_UTTERANCE_S * frames_per_s)
    quiet_limit = int(config.SILENCE_AFTER_SPEECH_S * frames_per_s)
    wait_limit = int(wait_s * frames_per_s)  # give up if nothing is said for this long
    loud = config.SILENCE_RMS
    while len(levels) < max_frames:
        if stop is not None and stop.is_set():
            break
        if waiting:
            level = waiting.pop(0)
        else:
            frame = mic.read()
            frames.append(frame)
            level = rms(frame)
        levels.append(level)
        if not speaking:
            speaking = sum(v > loud for v in levels[-8:]) >= 4
            if speaking and len(levels) > 10:
                room = float(np.percentile(levels[:-8], 20))     # how loud the room itself is
            if not speaking and len(levels) > wait_limit:
                break
            continue
        if len(levels) > 6 * frames_per_s:                       # a room that's noisy after all: don't wait forever
            room = max(room, float(np.percentile(levels, 10)))
        if level > loud:
            quiet_frames = 0
        elif level <= min(loud, max(loud * 0.65, room * 1.35)):
            quiet_frames += 1
        else:                                                    # in between: a soft word, or a creak in the room
            quiet_frames = max(0, quiet_frames - 1)
        if quiet_frames >= quiet_limit:
            break
    peak = max(levels, default=0.0)
    log.info("recorded %.1fs, loudest %.0f (needs %s), speech=%s", len(levels) / frames_per_s, peak, loud, speaking)
    # a very short word ("yes") is still worth transcribing after the wait
    return np.concatenate(frames) if frames and (speaking or sum(v > loud for v in levels) >= 2) else np.zeros(0, dtype=np.int16)


def save_wav(audio: np.ndarray, path: Path):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(config.SAMPLE_RATE)
        w.writeframes(audio.astype(np.int16).tobytes())


def transcribe_file(wav_path: Path, model: Path | None = None, language: str | None = None,
                    prompt: str = "") -> str:
    out_base = wav_path.with_suffix("")
    cmd = [config.WHISPER_CLI, "-m", str(model or config.WHISPER_MODEL), "-l", language or config.WHISPER_LANGUAGE,
           "-f", str(wav_path), "-otxt", "-of", str(out_base), "-np", "-t", "8"]
    if prompt:
        cmd += ["--prompt", prompt]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    text = out_base.with_suffix(".txt").read_text(encoding="utf-8").strip()
    if prompt:  # whisper sometimes "hears" its own hint when the audio is unclear
        text = text.replace(prompt, " ").replace(prompt.rstrip("."), " ")
    # drop non-speech tags like "[BLANK_AUDIO]", "(music)", "(끝)", "*sigh*"
    text = re.sub(r"[\[(（*♪].*?[\])）*♪]", " ", text)
    text = " ".join(text.split())
    if not re.search(r"\w", text) or len(text) < 2:
        return ""
    if _normalize(text) in PHANTOM_PHRASES or _looks_invented(text):
        log.info("ignored phantom phrase: %r", text)
        return ""
    return text


def called_me(text: str) -> bool:
    """True for "Louie", "Hey Louie, open Gmail" or "What time is it, Louie?"; False when the name is only
    mentioned ("It's Louie", a video) or made up by whisper from its own hint ("He's called Louie")."""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        m = re.search(config.WAKE_PATTERN, sentence, re.I)
        if not m:
            continue
        before = re.findall(r"[\w'’]+", sentence[:m.start()].lower())
        after = re.findall(r"[\w'’]+", sentence[m.end():])
        if before and re.fullmatch(r"(it|he|she|that|this|who|i|name)?['’]?(s|m)|is|was|am|called|named|and|with|to|for|from|by|of|the|mr|saint|st", before[-1]):
            continue
        if len(before) <= 2 or not after:
            return True
    return False


def without_name(text: str) -> str:
    """The request without the assistant's name around it; "" when only the name was said."""
    name = config.WAKE_PATTERN
    t = re.sub(r"^\W*(?:(?:hey|hi|okay|ok)\W+)?" + name + r"\W*", "", text, flags=re.I)
    if neural_voice.asked_for(text) is None:           # "switch to Lewis" keeps its last word
        t = re.sub(r"(?:\W+(?:hey|hi|okay|ok))?(?:^|\W+)" + name + r"\W*$", "", t, flags=re.I)
    return t.strip() if re.search(r"\w", t) else ""


def _looks_invented(text: str) -> bool:
    """Whisper's other habits on noise: one sentence repeated over and over, or strings of
    characters from a script the user doesn't speak."""
    sentences = [_normalize(x) for x in re.split(r"[.!?]+", text) if _normalize(x)]
    if len(sentences) >= 3 and len(set(sentences)) <= len(sentences) / 3:
        return True
    letters = [c for c in text if c.isalpha()]
    if letters and sum(c.isascii() for c in letters) / len(letters) < 0.6:
        return True
    return False


def _normalize(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s']", " ", text.lower()).split())


# Whisper was trained on lots of subtitled video, so on silence or noise it often "hears"
# these sign-offs. When one of them is the ENTIRE transcript, it's almost never real speech.
PHANTOM_PHRASES = {_normalize(p) for p in [
    "Thank you.", "Thank you very much.", "Thank you so much.", "Thanks.", "Thanks for watching!",
    "Thank you for watching.", "Thanks for watching and see you next time.", "Please subscribe.",
    "Like and subscribe.", "Bye.", "Bye bye.", "Goodbye.", "You", "Okay.", "Oh.", "Hmm.", "Uh.", "So.",
    "See you next time.", "I'll see you next time.", "Subtitles by the Amara.org community",
    "Salamat.", "Salamat po.", "감사합니다.", "시청해 주셔서 감사합니다.", "ご視聴ありがとうございました",
    "谢谢观看", "Merci.", "Gracias.",
]}


def transcribe(audio: np.ndarray) -> str:
    if audio.size < config.SAMPLE_RATE // 2:  # under half a second
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "utterance.wav"
        save_wav(audio, wav)
        return transcribe_file(wav)


VOICE_FILE = Path.home() / "Library" / "Application Support" / "Louie" / "voice.txt"   # the voice you locked in the menu
ELEVENLABS = "ElevenLabs"
_GOOD_MAC_VOICES = {"Daniel", "Arthur", "Oliver", "Jamie", "Malcolm", "Serena", "Kate", "Stephanie", "Martha", "Evan",
                    "Nathan", "Tom", "Alex", "Aaron", "Samantha", "Ava", "Zoe", "Allison", "Joelle", "Noelle", "Karen",
                    "Lee", "Matilda", "Moira", "Rishi"}


def chosen_voice() -> str:
    """The voice picked in Louie's menu: ELEVENLABS, one of Louie's own ("ai:Sentinel") or a Mac voice."""
    try:
        v = VOICE_FILE.read_text().strip()
    except OSError:
        v = ""
    default = getattr(config, "DEFAULT_VOICE", "")
    if not v and default.startswith(neural_voice.PREFIX) and neural_voice.installed():
        return default
    return v or (ELEVENLABS if getattr(config, "ELEVENLABS_VOICE_ID", "") else config.TTS_VOICE)


def mac_voices() -> list[tuple[str, str]]:
    """The natural-sounding English voices installed on this Mac: (name, accent)."""
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return []
    accents = {"en_GB": "British", "en_US": "American", "en_AU": "Australian", "en_IE": "Irish", "en_IN": "Indian",
               "en_ZA": "South African", "en_SCOTLAND": "Scottish"}
    found = []
    for line in out.splitlines():
        m = re.match(r"(.+?)\s+(en[_-]\w+)\s+#", line)
        if m and m[1].split()[0] in _GOOD_MAC_VOICES:
            found.append((m[1].strip(), accents.get(m[2].replace("-", "_"), "English")))
    return sorted(found, key=lambda v: (v[1] != "British", v[1], v[0]))


def loudness(audio: Path, step: float = 0.04) -> list[float]:
    """How loud a spoken file is over time, 0 to 1, one value every `step` seconds (moves the waves on screen)."""
    try:
        raw = subprocess.run([str(config.FFMPEG), "-loglevel", "error", "-i", str(audio), "-f", "s16le", "-ac", "1", "-ar", "8000", "-"],
                             capture_output=True, check=True, timeout=5).stdout
        size = int(8000 * step)
        x = np.frombuffer(raw[:len(raw) // 2 * 2], dtype="<i2").astype(np.float32)
        x = x[:len(x) // size * size].reshape(-1, size)
        if not len(x):
            return []
        loud = np.sqrt((x ** 2).mean(axis=1))
        return [round(float(v), 2) for v in np.clip(loud / max(1.0, float(np.percentile(loud, 95))), 0, 1)]
    except Exception as e:
        log.warning("couldn't measure the voice (%s)", e)
        return []


class Speaker:
    on_voice = None     # called with (loudness, step) just before he speaks
    problem = ""        # why the chosen voice isn't speaking right now ("" = fine)
    last_try = 0.0      # when ElevenLabs was last asked
    _rest_until = 0.0   # after a failure, stay with the Mac voice until then, so one answer never mixes two voices

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        if chosen_voice().startswith(neural_voice.PREFIX):
            neural_voice.warm_up(chosen_voice().removeprefix(neural_voice.PREFIX))

    def say(self, text: str):
        """Speak and wait until done (or until stop() is called).
        Uses the voice picked in the menu; if that one fails, the Mac voice."""
        if not text.strip():
            return
        voice = chosen_voice()
        own = voice.startswith(neural_voice.PREFIX)
        audio = self._elevenlabs(text) if voice == ELEVENLABS else self._own(text, voice) if own else None
        shape = loudness(audio) if audio and self.on_voice else []
        if self.on_voice:
            self.on_voice(shape, 0.04)
        if audio:
            self._proc = subprocess.Popen(["afplay", str(audio)])
        else:
            self._proc = subprocess.Popen(["say", "-v", config.TTS_VOICE if own or voice == ELEVENLABS else voice, "-r", str(config.TTS_RATE), text])
        self._proc.wait()
        self._proc = None
        if audio:
            audio.unlink(missing_ok=True)

    def _own(self, text: str, voice: str):
        """One of Louie's own voices, made on this Mac."""
        try:
            audio = neural_voice.make(text, voice.removeprefix(neural_voice.PREFIX))
            self.problem = ""
            return audio
        except Exception as e:
            self.problem = "voice engine failed"
            log.error("Louie's own voice failed (%s); using the Mac voice", e)
            return None

    def _elevenlabs(self, text: str):
        """Returns a temporary mp3 of `text` in your ElevenLabs voice, or None to use the Mac voice."""
        voice_id = getattr(config, "ELEVENLABS_VOICE_ID", "")
        key_file = getattr(config, "ELEVENLABS_KEY_FILE", None)
        if not voice_id or not key_file or not key_file.exists():
            return None
        if time.time() < self._rest_until:
            return None
        import json
        import urllib.error
        import urllib.request
        self.last_try = time.time()
        try:
            req = urllib.request.Request(
                f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128",
                data=json.dumps({"text": text, "model_id": config.ELEVENLABS_MODEL,
                                 **({"voice_settings": config.ELEVENLABS_SETTINGS}
                                    if getattr(config, "ELEVENLABS_SETTINGS", None) else {})}).encode(),
                headers={"xi-api-key": key_file.read_text().strip(), "Content-Type": "application/json",
                         "Accept": "audio/mpeg"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = r.read()
            f = Path(tempfile.mkstemp(suffix=".mp3", prefix="louie-")[1])
            f.write_bytes(data)
            self.problem = ""
            return f
        except urllib.error.HTTPError as e:
            why = e.read().decode("utf-8", "replace")
            self.problem = ("out of credits" if "quota" in why or "credits" in why
                            else "key can't speak" if "missing_permissions" in why else f"refused ({e.code})")
            self._rest_until = time.time() + 1800     # a refusal won't fix itself in a minute
            log.warning("ElevenLabs voice failed (%s: %s); using the Mac voice for 30 minutes", self.problem, why[:200])
            return None
        except Exception as e:
            self.problem = "can't be reached"
            self._rest_until = time.time() + 120
            log.warning("ElevenLabs voice failed (%s); using the Mac voice for 2 minutes", e)
            return None

    def picked(self):
        """The voice was changed in the menu: forget old problems and use it now."""
        self.problem, self._rest_until = "", 0.0

    def stop(self):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def chime(self):
        subprocess.Popen(["afplay", "/System/Library/Sounds/Tink.aiff"])

    def soft_chime(self):
        """Quieter cue: 'still listening for a follow-up'."""
        subprocess.Popen(["afplay", "-v", "0.4", "/System/Library/Sounds/Pop.aiff"])

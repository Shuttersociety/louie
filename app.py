"""Louie menu bar app: say "Hey Louie" (or click Talk now), speak, and Louie answers out loud."""
import logging
import os
import queue
import random
from pathlib import Path
import subprocess
import sys
import threading
import time

import rumps

import config
import hud_server
import remote
import jobs
import check_sounds
import syscheck
import tools
import neural_voice
import numpy as np

import voice
import voiceid
from brain import Brain

config.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(filename=config.LOG_FILE, level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("louie")

ICONS = {"idle": "🎙", "listening": "👂", "thinking": "💭", "working": "⚙️", "speaking": "🗣", "off": "🔇", "error": "⚠️"}


class LouieApp(rumps.App):
    def __init__(self):
        super().__init__("Louie", title=ICONS["idle"], quit_button=None)
        self.state, self.detail = "idle", "Starting…"
        self.wake_enabled = True
        self.talk_now = threading.Event()
        self.stop = threading.Event()
        self.speaker = voice.Speaker()
        self.brain = Brain(say=self._say, status=self._status)
        self.typed: queue.Queue = queue.Queue()
        # iPhone: its own conversation, replies returned as text instead of spoken on the Mac
        self._phone_reply: list[str] = []
        self.phone_brain = Brain(say=self._phone_reply.append, status=lambda _t: None)
        if config.REMOTE_ENABLED:
            remote.RemoteServer(self._ask_from_phone, talk=self._talk_from_phone).start()
        if config.KEEP_AWAKE:  # prevent system sleep for as long as this process lives
            subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        self.announcements: queue.Queue = queue.Queue()  # finished Claude Code jobs
        jobs.manager.announce = self.announcements.put
        tools.LEARN_VOICE = self.on_learn_voice
        self.hub = hud_server.Hub()
        self.hub.on_ask = self.typed.put
        self.hub.on_stop = self.speaker.stop
        self.speaker.on_voice = self.hub.voice
        self.hub.on_check = lambda: self.typed.put("System check")
        self.hub.on_open = lambda: self.set_core(True)
        self.hud_url = self.hub.start()
        self.hud_proc: subprocess.Popen | None = None
        # full-screen view and system check
        self.core_proc: subprocess.Popen | None = None
        self._hud_was_open = False              # bring little Louie back when the full-screen view closes
        self._core_lock = threading.Lock()
        self._check_lock = threading.Lock()
        self.mic: voice.Microphone | None = None
        self.last_audio = 0.0
        try:
            self.log_mark = config.LOG_FILE.stat().st_size   # only errors after this count
        except OSError:
            self.log_mark = 0
        tools.SYSTEM_CHECK = self._check_for_brain
        tools.FULL_SCREEN = self.set_core
        tools.CHANGE_VOICE = lambda n: self._save_voice(neural_voice.PREFIX + n)
        self._voice_changed = threading.Event()   # the menu is updated on the main thread
        self.core_item = rumps.MenuItem("Full screen view", callback=lambda _: self.set_core(not self._core_open()), key="f")
        self.hud_item = rumps.MenuItem("Show HUD", callback=self.toggle_hud, key="h")
        self.mic_menu = rumps.MenuItem("Microphone")
        self.refresh_mic_menu()
        self.voice_menu = rumps.MenuItem("Voice")
        self.refresh_voice_menu()
        self.notch_item = rumps.MenuItem("Notch (under the camera)", callback=lambda _: self.set_hud_mode("notch"))
        self.float_item = rumps.MenuItem("Floating (flies around)", callback=lambda _: self.set_hud_mode("float"))
        self.orb_item = rumps.MenuItem("Orb (instead of little Louie)", callback=lambda _: self.set_hud_mode("orb"))
        self._tick_hud_mode(self._hud_mode())

        self.status_item = rumps.MenuItem("Starting…")
        self.wake_item = rumps.MenuItem("Listen for “Hey Louie”", callback=self.toggle_wake)
        self.wake_item.state = 1
        self.voice_only = config.VOICE_ID_ENABLED
        self.voiceid: voiceid.VoiceID | None = None
        self.enroll_now = threading.Event()
        self.voice_item = rumps.MenuItem("Only answer my voice", callback=self.toggle_voice_only)
        self.voice_item.state = int(self.voice_only)
        # a Filipino joke in Tagalog every now and then
        self.jokes_on = getattr(config, "JOKES_ENABLED", True)
        self.recent_jokes: list[str] = []
        self.next_joke = time.time() + random.uniform(10, 25) * 60
        self.jokes_item = rumps.MenuItem("Tagalog jokes now and then", callback=self.toggle_jokes)
        self.jokes_item.state = int(self.jokes_on)
        self.menu = [
            self.status_item,
            None,
            rumps.MenuItem("Talk now", callback=self.on_talk_now, key="a"),
            rumps.MenuItem("Stop talking", callback=lambda _: self.speaker.stop()),
            self.wake_item,
            self.voice_item,
            self.jokes_item,
            rumps.MenuItem("Learn my voice…", callback=self.on_learn_voice),
            rumps.MenuItem("New conversation", callback=self.new_conversation),
            None,
            rumps.MenuItem("System check", callback=lambda _: self.typed.put("System check"), key="k"),
            self.core_item,
            self.hud_item,
            self.notch_item,
            self.float_item,
            self.orb_item,
            None,
            self.mic_menu,
            self.voice_menu,
            rumps.MenuItem("Open notes", callback=self.open_notes),
            rumps.MenuItem("Open log", callback=lambda _: subprocess.Popen(["open", str(config.LOG_FILE)])),
            None,
            rumps.MenuItem("Restart Louie", callback=self.restart),
            rumps.MenuItem("Quit Louie", callback=self.quit),
        ]
        threading.Thread(target=self._loop, daemon=True).start()
        if config.HUD_ON_START:
            self.toggle_hud(None)
        if getattr(config, "CORE_ON_START", False):
            self.set_core(True)

    # ---- UI (updated from a timer on the main thread) ----
    @rumps.timer(0.3)
    def _refresh(self, _):
        icon = ICONS["off"] if (self.state == "idle" and not self.wake_enabled) else ICONS.get(self.state, ICONS["idle"])
        self.title = icon
        self.status_item.title = self.detail
        self.hud_item.state = int(self._hud_open())
        self.core_item.state = int(self._core_open())
        if self._voice_changed.is_set():
            self._voice_changed.clear()
            self.refresh_voice_menu()
        if self.mic and self.mic.changed.is_set():
            self.mic.changed.clear()
            self.refresh_mic_menu()
        if self._hud_was_open and not self._core_open():   # full-screen view was closed: little Louie returns
            self._hud_was_open = False
            if not self._hud_open():
                self.toggle_hud(None)

    def _set(self, state, detail):
        self.state, self.detail = state, detail
        self._publish()

    def _publish(self):
        shown = "off" if (self.state == "idle" and not self.wake_enabled) else self.state
        self.hub.state(shown, self.detail)

    def _status(self, text):
        self._set("working" if text.startswith("Working") else "thinking", text)

    def _say(self, text):
        log.info("louie: %s", text)
        self.hub.say("louie", text)
        self._set("speaking", text[:60] + ("…" if len(text) > 60 else ""))
        self.speaker.say(text)

    def toggle_wake(self, item):
        self.wake_enabled = not self.wake_enabled
        item.state = int(self.wake_enabled)
        if self.state == "idle":
            self._set("idle", self._idle_text())

    def toggle_jokes(self, item):
        self.jokes_on = not self.jokes_on
        item.state = int(self.jokes_on)

    # ---- jokes ----
    def _schedule_joke(self):
        lo, hi = getattr(config, "JOKE_EVERY_MIN", (45, 90))
        self.next_joke = time.time() + random.uniform(lo, hi) * 60

    def _joke_due(self) -> bool:
        if not (self.jokes_on and self.state == "idle" and time.time() >= self.next_joke):
            return False
        quiet_from, quiet_to = getattr(config, "JOKE_QUIET_HOURS", (23, 8))
        h = time.localtime().tm_hour
        try:
            import Quartz
            idle = Quartz.CGEventSourceSecondsSinceLastEventType(
                Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGAnyInputEventType)
        except Exception:
            idle = 0
        if h >= quiet_from or h < quiet_to or idle > 5 * 60:   # late at night, or nobody at the Mac
            self.next_joke = time.time() + 10 * 60              # look again in 10 minutes
            return False
        return True

    def _tell_joke(self):
        self._schedule_joke()
        avoid = "\n".join(f"- {j}" for j in self.recent_jokes[-8:]) or "(none yet)"
        try:
            msg = self.brain.client.messages.create(
                model=config.MODEL, max_tokens=2000, output_config={"effort": "low"},
                system="You are Louie, a warm, witty voice assistant. Your words are read aloud by a speech synthesizer.",
                messages=[{"role": "user", "content": (
                    "Tell me one short, clean, funny Filipino joke in Tagalog (a little Taglish is fine): "
                    "a pun, a corny 'banat', a hugot line or a tok-tok joke. At most two short sentences, "
                    "nothing offensive, no emoji, no stage directions, no explanation. Reply with exactly one joke and nothing else.\n"
                    f"Don't repeat any of these:\n{avoid}")}],
            )
            joke = "".join(b.text for b in msg.content if b.type == "text").strip()
            joke = joke.split("\n\n")[-1].strip()   # if it ever gives more than one, keep the last
        except Exception:
            log.exception("joke failed")
            return
        if not joke:
            return
        self.recent_jokes.append(joke)
        log.info("joke time")
        self.speaker.soft_chime()
        self._say(joke)

    def on_learn_voice(self, _=None):
        log.info("voice setup requested")
        self.enroll_now.set()
        if self.state == "idle":
            self._set("thinking", "Starting voice setup…")

    def _talk_from_phone(self, text: str):
        """The iPhone as a microphone: Louie handles it like a typed request and answers out loud here."""
        log.info("iphone mic: %s", text)
        request = voice.without_name(text)
        if request:
            self.typed.put(request)
        else:                               # Siri only caught the name: listen here, on the Mac
            self.talk_now.set()

    def _ask_from_phone(self, text: str) -> str:
        log.info("iphone: %s", text)
        text = voice.without_name(text)
        if not text:
            return "I only heard my name. What would you like me to do?"
        self.hub.say("you", f"📱 {text}")
        if syscheck.wants_check(text):
            reply = self._check_for_brain().splitlines()[0]
        else:
            self._phone_reply.clear()
            self.phone_brain.handle(text)
            reply = " ".join(self._phone_reply).strip()
        log.info("louie (to iphone): %s", reply)
        self.hub.say("louie", reply)
        return reply

    def toggle_voice_only(self, item):
        self.voice_only = not self.voice_only
        item.state = int(self.voice_only)

    def on_talk_now(self, _):
        self.talk_now.set()

    def open_notes(self, _):
        config.NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
        config.NOTES_FILE.touch(exist_ok=True)
        subprocess.Popen(["open", str(config.NOTES_FILE)])

    def new_conversation(self, _):
        self.brain.reset()
        self.hub.clear()

    # ---- HUD window ----
    def _hud_open(self):
        return self.hud_proc is not None and self.hud_proc.poll() is None

    HUD_MODE_FILE = Path.home() / "Library" / "Application Support" / "Louie" / "hud_mode.txt"

    def _hud_mode(self) -> str:
        try:
            m = self.HUD_MODE_FILE.read_text().strip()
            return m if m in ("notch", "orb") else "float"
        except OSError:
            return getattr(config, "HUD_MODE", "notch" if getattr(config, "HUD_NOTCH", False) else "float")

    def _tick_hud_mode(self, mode: str):
        self.notch_item.state = int(mode == "notch")
        self.float_item.state = int(mode == "float")
        self.orb_item.state = int(mode == "orb")

    def refresh_mic_menu(self):
        """List the Mac's microphones and tick your favourite. If it's away, say so and show the stand-in."""
        current = voice.favourite_mic()
        try:
            self.mic_menu.clear()           # empty on first build, before the menu is attached
        except AttributeError:
            pass
        auto = rumps.MenuItem("Mac's default", callback=lambda _: self.set_mic(""))
        auto.state = int(not current)
        self.mic_menu.add(auto)
        self.mic_menu.add(None)
        names = list(self.mic.names) if self.mic else []
        here = False
        for name in names:
            mine = bool(current) and current.lower() in name.lower()
            here = here or mine
            label = name if mine or not self.mic or name != self.mic.name or not current else f"{name} (standing in)"
            item = rumps.MenuItem(label, callback=lambda _, n=name: self.set_mic(n))
            item.state = int(mine)
            self.mic_menu.add(item)
        if current and names and not here:
            item = rumps.MenuItem(f"{current} (not connected)", callback=lambda _: self.set_mic(current))
            item.state = 1
            self.mic_menu.add(item)

    def set_mic(self, name: str):
        """Your favourite microphone: remembered for good, and Louie switches to it without restarting."""
        voice.MIC_FILE.parent.mkdir(parents=True, exist_ok=True)
        voice.MIC_FILE.write_text(name)
        log.info("microphone chosen: %s", name or "Mac's default")
        self.refresh_mic_menu()
        if self.mic:
            self.mic.picked()

    def refresh_voice_menu(self):
        """Louie's voices; the ticked one is locked in for good."""
        now = voice.chosen_voice()
        try:
            self.voice_menu.clear()
        except AttributeError:
            pass
        choices = [(neural_voice.PREFIX + n, f"{n} ({v[4]})") for n, v in neural_voice.VOICES.items()] if neural_voice.installed() else []
        if getattr(config, "ELEVENLABS_VOICE_ID", ""):
            choices.append((voice.ELEVENLABS, "ElevenLabs (uses credits)"))
        choices += [(name, f"Mac: {name}, {accent}") for name, accent in voice.mac_voices()]
        for key, label in choices:
            item = rumps.MenuItem(label, callback=lambda _, k=key: self.set_voice(k))
            item.state = int(key == now)
            self.voice_menu.add(item)

    def set_voice(self, name: str):
        """Picked in the menu."""
        self._save_voice(name)
        self.announcements.put("This is my voice from now on.")      # let you hear it

    def _save_voice(self, name: str):
        voice.VOICE_FILE.parent.mkdir(parents=True, exist_ok=True)
        voice.VOICE_FILE.write_text(name)
        log.info("voice chosen: %s", name)
        self.speaker.picked()
        self._voice_changed.set()

    def restart(self, _=None):
        """Start Louie again (after changing his files or settings)."""
        if self._core_open():
            self.core_proc.terminate()
        subprocess.Popen(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/com.louie.assistant"])

    def set_hud_mode(self, mode: str):
        """"notch" (small, under the camera), "float" (flies around) or "orb" (the orb, stays put). Remembered."""
        self.HUD_MODE_FILE.parent.mkdir(parents=True, exist_ok=True)
        self.HUD_MODE_FILE.write_text(mode)
        self._tick_hud_mode(mode)
        log.info("HUD mode: %s", mode)
        if self._hud_open():          # restart the HUD in the new mode
            self.toggle_hud(None)
            time.sleep(0.4)
            self.toggle_hud(None)

    def toggle_hud(self, _):
        if self._hud_open():
            self.hud_proc.terminate()
            self.hud_proc = None
        else:
            hud = str(config.Path(__file__).with_name("hud.py"))
            self.hud_proc = subprocess.Popen([sys.executable, hud, self.hud_url])

    # ---- full-screen view ----
    def _core_open(self):
        return self.core_proc is not None and self.core_proc.poll() is None

    def set_core(self, show: bool):
        """Open or close the full-screen view. Little Louie hides while it's open."""
        with self._core_lock:
            if show == self._core_open():
                return
            if not show:
                self.core_proc.terminate()       # _refresh notices and brings little Louie back
                return
            self.hub.core_ready.clear()
            window = str(config.Path(__file__).with_name("core_window.py"))
            self.core_proc = subprocess.Popen([sys.executable, window, self.hud_url.replace("/?", "/core?")])
            if self._hud_open():
                self.hud_proc.terminate()
                self.hud_proc = None
                self._hud_was_open = True

    # ---- system check ----
    def _on_level(self, rms):
        self.last_audio = time.time()
        self.hub.level(rms)

    def _system_check(self):
        """"Louie, system check": runs without Claude, shows the checklist live and says the result."""
        if getattr(config, "CORE_OPEN_ON_CHECK", True) and not self._core_open():
            self.set_core(True)
            self.hub.core_ready.wait(6)
            time.sleep(0.6)                      # let the window finish sliding in
        with self._check_lock:
            self._say("System check.")               # waits until he has finished the words
            self._set("working", "Checking…")
            sounds = getattr(config, "CHECK_SOUNDS", True)
            if sounds:
                time.sleep(getattr(config, "CHECK_GAP_S", 0.6))
            draw = check_sounds.with_sounds(self.hub.check)      # the power-up starts here
            if sounds:
                time.sleep(1.0)                      # let it rise before the first line
            box = syscheck.run(self, draw)
            if sounds:
                time.sleep(1.0)                      # and let the closing chime ring before he gives the result
        self._say(syscheck.summary(box))

    def _check_for_brain(self) -> str:
        """The same check when Claude (or the iPhone) asks for it: returns the results as text."""
        with self._check_lock:
            items = syscheck.run(self, self.hub.check)
        return syscheck.summary(items) + "\n" + "\n".join(f"- {i['name']}: {i['status']}, {i['note']}" for i in items)

    def quit(self, _):
        self.stop.set()
        self.speaker.stop()
        if self._core_open():
            self.core_proc.terminate()
        if self._hud_open():
            self.hud_proc.terminate()
        rumps.quit_application()

    # ---- listening loop (background thread) ----
    def _idle_text(self):
        if not self.wake_enabled:
            return "Wake word off: use Talk now"
        h = time.localtime().tm_hour
        part = "morning" if 5 <= h < 12 else "afternoon" if h < 17 else "evening" if h < 22 else "night"
        name = getattr(config, "HUD_NAME", "there")
        return f"Good {part}, {name}" if part != "night" else f"Still up, {name}?"

    def _loop(self):
        try:
            wake = voice.WakeWord()
            mic = voice.Microphone()
            self.mic = mic
            mic.on_level = self._on_level
            mic.on_status = lambda text: self._set("error", text) if text else self._set("idle", self._idle_text())
        except Exception as e:
            log.exception("audio setup failed")
            import sounddevice as sd
            has_input = any(d["max_input_channels"] > 0 for d in sd.query_devices())
            self._set("error", f"Microphone problem: {e}"[:80] if has_input
                      else "No microphone found: plug one in, then restart Louie")
            return
        try:
            self.voiceid = voiceid.VoiceID()
        except Exception:
            log.exception("voice recognition unavailable")
        if config.GREET_ON_START and _first_start_since_boot():
            self._say(_greeting())
        self._set("idle", self._idle_text())
        mic.drain()
        while not self.stop.is_set():
            if self.enroll_now.is_set():
                self.enroll_now.clear()
                self._enroll(mic)
                wake.reset()
                mic.drain()
                self._set("idle", self._idle_text())
                continue
            try:
                news = self.announcements.get_nowait()  # a background job finished
                self.speaker.chime()
                self._say(news)
                self._set("idle", self._idle_text())
                mic.drain()
                continue
            except queue.Empty:
                pass
            if self._joke_due():
                self._tell_joke()
                self._set("idle", self._idle_text())
                mic.drain()
                continue
            try:
                typed = self.typed.get_nowait()  # typed into the HUD
            except queue.Empty:
                typed = ""
            triggered = bool(typed) or self.talk_now.is_set()
            by_voice = False
            if not triggered:
                mic.follow()        # back to your favourite microphone if it has returned
                frame = mic.read()
                triggered = by_voice = self.wake_enabled and wake.heard(frame)
            if not triggered:
                continue
            self.talk_now.clear()
            said, wake.command = typed or wake.command, ""
            wake_audio, wake.last_audio = (wake.last_audio if by_voice else None), None
            try:
                self._converse(mic, said, chime=not typed, wake_audio=wake_audio)
            except Exception:
                log.exception("conversation failed")
                self._set("error", "Something went wrong (see log)")
                time.sleep(2)
            wake.reset()
            mic.drain()
            self._set("idle", self._idle_text())
        mic.close()

    def _converse(self, mic, text="", chime=True, wake_audio=None):
        """One request, then keep listening briefly for follow-ups without the wake word.
        wake_audio is set when the wake word started this; then the voice must be the owner's."""
        check = wake_audio is not None and self._voice_check_on()
        if text and check and not self.voiceid.is_owner(wake_audio):  # "Louie, <request>" in one breath
            return self._not_you()
        if not text and getattr(mic, "silent", False):
            return self._say("My microphone is silent. Open the MacBook's lid, or pick another microphone in my menu.")
        early = mic.piled_up() if not text and wake_audio is not None else []
        if sum(voice.rms(f) > config.SILENCE_RMS for f in early) < 3:
            early = []                      # you're waiting for him: chime, then listen
        if chime and not early:
            self.speaker.chime()
        if not text:  # name said alone: wait for the request
            audio = np.zeros(0, dtype=np.int16)
            for attempt in range(3):        # a noise or just his name again: keep listening
                text, audio = self._listen(mic, "Listening…", wait_s=getattr(config, "WAIT_FOR_REQUEST_S", 8), early=early, fresh=not attempt)
                if text and not voice.without_name(text):
                    log.info("only my name in %r; still listening", text[:60])
                text, early = voice.without_name(text), []
                if text or audio.size == 0 or self.stop.is_set():
                    break
            if not text:
                log.info("after the wake word: didn't catch anything")
                self._set("idle", "Didn't catch anything")
                return
            if check and not self.voiceid.is_owner(np.concatenate([wake_audio, audio])):
                return self._not_you()
        while text and not self.stop.is_set():
            log.info("you: %s", text)
            self.hub.say("you", text)
            if syscheck.wants_check(text):
                return self._system_check()
            name = neural_voice.asked_for(text) if neural_voice.installed() else None
            if name:
                self._save_voice(neural_voice.PREFIX + name)
                return self._say(f"{name} here. This is my voice from now on.")
            self._set("thinking", f"You: {text[:55]}")
            self.brain.handle(text)
            if config.FOLLOW_UP_S <= 0:
                return
            mic.drain()  # don't hear Louie's own reply
            self.speaker.soft_chime()
            text, audio = self._listen(mic, "Listening for a follow-up…", wait_s=config.FOLLOW_UP_S)
            if text and check and not self.voiceid.is_owner(audio):
                return self._not_you()

    def _voice_check_on(self):
        return self.voice_only and self.voiceid is not None and self.voiceid.enrolled

    def _not_you(self):
        log.info("ignored a request: voice didn't match")
        self._set("idle", "Ignored: that didn't sound like you")
        time.sleep(2)

    def _listen(self, mic, label, wait_s, early=None, fresh=True):
        """Returns (text, audio). `early`: what you already said before he started listening."""
        if fresh and not early:
            time.sleep(getattr(config, "CHIME_SETTLE_S", 0.15))
            mic.drain()  # don't record the chime
        self._set("listening", label)
        audio = voice.record_utterance(mic, self.stop, wait_s=wait_s, already=early)
        if audio.size == 0:
            return "", audio
        self._set("thinking", "Transcribing…")
        try:
            return voice.transcribe(audio), audio
        except Exception:
            log.exception("transcription failed")
            self._say("Sorry, my hearing glitched. Try again?")
            return "", audio

    def _enroll(self, mic):
        """Learn the owner's voice from five read-aloud sentences."""
        if self.voiceid is None:
            self._say("Sorry, voice recognition isn't available on this Mac.")
            return
        self._say("Let's learn your voice. After each chime, say the sentence I read out. It's also shown in my window.")
        clips = []
        for i, sentence in enumerate(voiceid.ENROLL_SENTENCES, 1):
            for attempt in range(2):
                self._say(f"Number {i}. {sentence}" if attempt == 0 else "I didn't catch that. Once more, please.")
                self.speaker.chime()
                time.sleep(0.15)
                mic.drain()
                self._set("listening", f"Say: {sentence}")
                audio = voice.record_utterance(mic, self.stop, wait_s=6)
                if audio.size >= config.SAMPLE_RATE:
                    clips.append(audio)
                    break
            if self.stop.is_set():
                return
        try:
            self.voiceid.enroll(clips)
        except ValueError:
            self._say("I couldn't hear you clearly enough. Let's try again later from the menu.")
            return
        self.voice_only = True
        self.voice_item.state = 1
        self._say("Thank you. I know your voice now, and I'll only take requests from you.")

def _boot_time() -> float:
    out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout
    return float(out.split("sec =")[1].split(",")[0])  # "{ sec = 1765590000, usec = ... }"


def _first_start_since_boot() -> bool:
    """True once per Mac start-up, so crash restarts or manual restarts don't greet again."""
    marker = config.LOG_FILE.with_name("louie.last_greeting")
    try:
        last = float(marker.read_text())
    except (OSError, ValueError):
        last = 0.0
    try:
        boot = _boot_time()
    except Exception:
        return False
    if last >= boot:
        return False
    marker.write_text(str(time.time()))
    return True


def _greeting() -> str:
    now = time.localtime()
    part = "morning" if now.tm_hour < 12 else "afternoon" if now.tm_hour < 18 else "evening"
    when = time.strftime("%-I:%M on %A", now)
    name = config.USER_NAME
    return f"Good {part}, {name}. It's {when}. Louie at your service; just say my name when you need me."


def _only_one_louie():
    """Exit quietly if Louie is already running (e.g. auto-started at login)."""
    import fcntl
    lock = open(config.LOG_FILE.with_suffix(".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Louie is already running (look for the microphone icon in the menu bar).")
        sys.exit(0)
    return lock


if __name__ == "__main__":
    _lock = _only_one_louie()
    louie = LouieApp()
    try:
        from AppKit import NSApplication
        NSApplication.sharedApplication().setActivationPolicy_(1)    # lives in the menu bar: no Python icon in the Dock
    except Exception as e:
        log.info("Dock icon stays (%s)", e)
    louie.run()

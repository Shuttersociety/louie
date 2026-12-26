"""Louie's own voices: natural speech made on this Mac (Kokoro, open source). Free, offline, no credits.
Two of the styles add a machine effect with ffmpeg. The voice files are in models/kokoro."""
import difflib
import logging
import re
import subprocess
import tempfile
import threading
import time
import wave
from collections import OrderedDict
from pathlib import Path

import numpy as np

import config

log = logging.getLogger("louie.neural")
FOLDER = Path(__file__).with_name("models") / "kokoro"
PREFIX = "ai:"          # how these are written in voice.txt, e.g. "ai:Sentinel"


def _machine(pitch: float, extra: str = "") -> str:
    """Cold and metallic; a lower pitch is darker."""
    shift = f"asetrate={round(24000 * pitch)},aresample=44100,atempo={0.98 / pitch:.4f}"
    return (f"[0]asplit=2[a][c];[a]{shift}[a1];[c]{shift},highpass=f=500,aecho=0.9:0.9:7|13:0.5|0.35,"
            "flanger=delay=2:depth=1:regen=60:speed=0.1,volume=0.6[c1];[a1][c1]amix=inputs=2:normalize=0,"
            f"{extra}equalizer=f=2600:t=q:w=1.2:g=3,acompressor=threshold=0.15:ratio=3,volume=1.3,alimiter=limit=0.85")


_TITAN = ("[0]asplit=3[a][b][c];[a]asetrate=20640,aresample=44100,atempo=1.1163[a1];"
          "[b]asetrate=16320,aresample=44100,atempo=1.4118,lowpass=f=900,volume=0.55[b1];"
          "[c]asetrate=20640,aresample=44100,atempo=1.1163,highpass=f=1400,flanger=delay=4:depth=1.5:regen=45:speed=0.15,volume=0.45[c1];"
          "[a1][b1][c1]amix=inputs=3:normalize=0,bass=g=4:f=110,aecho=0.85:0.6:23|41:0.22|0.14,"
          "acompressor=threshold=0.15:ratio=3:attack=8:release=120,volume=1.4,alimiter=limit=0.85")

# name: (voice, accent, speed, effect, what the menu says)
VOICES = {
    "Sentinel": ("bm_george", "en-gb", 0.97, _machine(0.93), "cold machine"),
    "Sentinel Dark": ("bm_george", "en-gb", 0.97, _machine(0.84, "bass=g=4:f=110,"), "deeper machine"),
    "Titan": ("bm_lewis", "en-gb", 0.92, _TITAN, "heavy machine"),
    "Titan Two": ("am_onyx", "en-us", 0.92, _TITAN, "heavy machine, American"),
    "George": ("bm_george", "en-gb", 1.0, "", "British man"),
    "Lewis": ("bm_lewis", "en-gb", 1.0, "", "British man"),
    "Daniel": ("bm_daniel", "en-gb", 1.0, "", "British man"),
    "Fable": ("bm_fable", "en-gb", 1.0, "", "British man"),
    "Michael": ("am_michael", "en-us", 1.0, "", "American man"),
    "Onyx": ("am_onyx", "en-us", 1.0, "", "American man"),
    "Emma": ("bf_emma", "en-gb", 1.0, "", "British woman"),
    "Heart": ("af_heart", "en-us", 1.0, "", "American woman"),
}

_lock = threading.Lock()
_engine = None
_recent: OrderedDict = OrderedDict()     # short phrases he says a lot ("System check."), ready to play


_HEARD_AS = {"hart": "heart", "hearts": "heart", "harte": "heart", "sentinal": "sentinel", "centinel": "sentinel", "sentinels": "sentinel",
             "titan 2": "titan two", "titan too": "titan two", "titan to": "titan two", "louis": "lewis", "louie": "lewis", "luis": "lewis",
             "onix": "onyx", "micheal": "michael"}
_SWITCH = re.compile(r"^(?:hey |ok |okay |please |louie |louis |lewis |luis |can you |could you |now )*(?:switch|change|go|set|use|try|speak|talk)\b(.*)$")


def asked_for(text: str) -> str | None:
    """The voice named in a short request like "switch to Heart" or "use the Sentinel voice", else None."""
    t = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    t = re.sub(r"\s+", " ", t).strip()
    m = _SWITCH.match(t)
    if not m or len(t.split()) > 10:
        return None
    rest = re.sub(r"^(?:\s*(?:back|over|your|the|voice|to|with|in|like|as|using|a))*\s+", "", " " + m[1].strip() + " ").strip()
    rest = re.sub(r"(?:\s+(?:voice|please|now|again|instead|mate|for me))+$", "", " " + rest).strip()
    rest = _HEARD_AS.get(rest, rest)
    names = {n.lower(): n for n in VOICES}
    if rest in names:
        return names[rest]
    if "voice" in t:                                     # clearly about the voice: allow a small mishearing
        close = difflib.get_close_matches(rest, names, n=1, cutoff=0.75)
        if close:
            return names[close[0]]
    return None


def installed() -> bool:
    return (FOLDER / "kokoro-v1.0.onnx").exists() and (FOLDER / "voices-v1.0.bin").exists()


def _load():
    global _engine
    if _engine is None:
        from kokoro_onnx import Kokoro
        began = time.time()
        _engine = Kokoro(str(FOLDER / "kokoro-v1.0.onnx"), str(FOLDER / "voices-v1.0.bin"))
        log.info("voice engine loaded in %.1fs", time.time() - began)
    return _engine


def _temp() -> Path:
    import os
    fd, name = tempfile.mkstemp(suffix=".wav", prefix="louie-")
    os.close(fd)
    return Path(name)


def make(text: str, name: str) -> Path:
    """Say `text` in one of VOICES; returns a temporary .wav to play."""
    voice, accent, speed, effect, _ = VOICES[name]
    with _lock:
        key = (name, text)
        data = _recent.get(key)
        if data is None:
            began = time.time()
            sound, rate = _load().create(text, voice=voice, speed=speed, lang=accent)
            sound = np.asarray(sound, dtype=np.float32)
            sound = sound / max(1e-6, float(np.abs(sound).max())) * 0.8
            raw, out = _temp(), _temp()
            try:
                with wave.open(str(raw), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(rate)
                    w.writeframes((sound * 32767).astype("<i2").tobytes())
                source = raw
                if effect:
                    try:
                        subprocess.run([str(config.FFMPEG), "-y", "-loglevel", "error", "-i", str(raw), "-filter_complex", effect,
                                        "-ar", "24000", "-ac", "1", str(out)], check=True, capture_output=True, timeout=20)
                        source = out
                    except Exception as e:       # no effect is better than a different voice
                        log.error("machine effect failed (%s); playing the plain voice", e)
                data = source.read_bytes()
            finally:
                raw.unlink(missing_ok=True)
                out.unlink(missing_ok=True)
            log.info("made %.1fs of speech in %.2fs", len(sound) / rate, time.time() - began)
            if len(text) <= 60:
                _recent[key] = data
                if len(_recent) > 40:
                    _recent.popitem(last=False)
    path = _temp()
    path.write_bytes(data)
    return path


def warm_up(name: str):
    """Load the engine and a few everyday phrases in the background, so the first answer isn't slow."""
    def go():
        try:
            for phrase in ("System check.", "Hello, sir.", "On it, this will take a minute."):
                make(phrase, name).unlink(missing_ok=True)
        except Exception:
            log.exception("voice warm-up failed")
    threading.Thread(target=go, daemon=True).start()

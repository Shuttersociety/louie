"""Voice recognition: Louie learns your voice once, then only answers requests that sound like you.
Runs fully on this Mac (sherpa-onnx + the CAM++ voice model). Your voiceprint is just a list of numbers,
saved in config.VOICEPRINT_FILE; no recordings are kept."""
import logging

import numpy as np

import config

log = logging.getLogger("louie.voiceid")

ENROLL_SENTENCES = [
    "Louie, what's on my schedule today?",
    "The quick brown fox jumps over the lazy dog.",
    "Please make my latest video vertical and add subtitles.",
    "I'd like a cup of coffee and a quiet afternoon.",
    "Louie, remind me to call the client at three o'clock.",
]


class VoiceID:
    def __init__(self):
        import sherpa_onnx

        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(config.VOICE_MODEL), num_threads=2)
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self.voiceprint: np.ndarray | None = None
        if config.VOICEPRINT_FILE.exists():
            self.voiceprint = np.load(config.VOICEPRINT_FILE)

    @property
    def enrolled(self) -> bool:
        return self.voiceprint is not None

    @staticmethod
    def _trim(audio: np.ndarray) -> np.ndarray:
        """Cut silence off both ends: it makes voices harder to tell apart."""
        frame = config.SAMPLE_RATE // 50  # 20 ms
        n = audio.size // frame
        if n == 0:
            return audio
        loud = [i for i in range(n)
                if np.sqrt(np.mean(audio[i * frame:(i + 1) * frame].astype(np.float32) ** 2)) > config.SILENCE_RMS]
        if not loud:
            return audio
        return audio[max(0, loud[0] - 5) * frame:min(n, loud[-1] + 6) * frame]

    def embed(self, audio: np.ndarray) -> np.ndarray:
        audio = self._trim(audio)
        stream = self.extractor.create_stream()
        stream.accept_waveform(config.SAMPLE_RATE, audio.astype(np.float32) / 32768.0)
        stream.input_finished()
        v = np.array(self.extractor.compute(stream), dtype=np.float32)
        return v / (np.linalg.norm(v) + 1e-9)

    def enroll(self, clips: list[np.ndarray]):
        vecs = [self.embed(c) for c in clips if c.size >= config.SAMPLE_RATE]  # at least 1 s each
        if len(vecs) < 3:
            raise ValueError("not enough clear speech")
        v = np.mean(vecs, axis=0)
        self.voiceprint = v / np.linalg.norm(v)
        config.VOICEPRINT_FILE.parent.mkdir(parents=True, exist_ok=True)
        np.save(config.VOICEPRINT_FILE, self.voiceprint)
        consistency = [float(x @ self.voiceprint) for x in vecs]
        log.info("voice learned from %d clips (match to own voiceprint: %s)", len(vecs),
                 ", ".join(f"{c:.2f}" for c in consistency))

    def forget(self):
        self.voiceprint = None
        config.VOICEPRINT_FILE.unlink(missing_ok=True)

    def score(self, audio: np.ndarray) -> float:
        return float(self.embed(audio) @ self.voiceprint)

    def is_owner(self, audio: np.ndarray) -> bool:
        """True if the audio sounds like the enrolled voice (or nobody is enrolled yet)."""
        if not self.enrolled or audio.size < config.SAMPLE_RATE * 0.5:
            return True  # nothing to compare against, or too short to judge fairly
        s = self.score(audio)
        ok = s >= config.VOICE_MATCH_THRESHOLD
        log.info("voice match %.2f (needs %.2f): %s", s, config.VOICE_MATCH_THRESHOLD, "you" if ok else "not you")
        return ok

"""Piper: local, offline neural TTS (pip install piper-tts onnx, plus voice files in PIPER_VOICES_DIR).

Word timings come from the model's phoneme alignments: espeak separates words with a " " phoneme, so the audio
samples between separators are one spoken word. When the spoken words don't line up with the written ones
(e.g. "400" is spoken as two words), timings are spread by word length and flagged as estimated.
"""
import io
import os
import re
import subprocess
import threading
import wave
from pathlib import Path

import numpy as np

from ..schemas import ErrorCategory as C, GatewayError
from .base import ProviderCall, ProviderHealth, ProviderReply, SpeechReply

GAP_S = 0.3  # pause between sentences
# Only spaces separate words: espeak also writes "." inside Arabic words as a syllable break (measured: "dˤˈa.χmun").
_BOUNDARY = {" ", "^", "$"}  # word separator, sentence start, sentence end


def written_words(text: str) -> list[tuple[int, int]]:
    """Character spans of the words a voice will speak (tokens with a letter or digit)."""
    return [(m.start(), m.end()) for m in re.finditer(r"\S+", text) if re.search(r"\w", m.group())]


def spread_marks(text: str, start_ms: int, end_ms: int) -> list[dict]:
    """Estimated timings: the speaking time shared out by word length."""
    words = written_words(text)
    total = sum(e - s for s, e in words) or 1
    marks, t = [], float(start_ms)
    for s, e in words:
        d = (end_ms - start_ms) * (e - s) / total
        marks.append({"start_ms": int(t), "end_ms": int(t + d), "char_start": s, "char_end": e})
        t += d
    return marks


def spoken_spans(alignments, offset: int) -> list[tuple[int, int]]:
    """Sample ranges of the words in one sentence, from phoneme alignments."""
    spans, cur, start, voiced = [], offset, offset, False
    for a in alignments:
        if a.phoneme in _BOUNDARY:
            if voiced:
                spans.append((start, cur))
            voiced = False
        elif not voiced:
            start, voiced = cur, True
        cur += int(a.num_samples)
    if voiced:
        spans.append((start, cur))
    return spans


class PiperProvider:
    name = "piper"

    def __init__(self, voices_dir: str | Path | None = None):
        from ...config import Settings

        self.dir = Path(voices_dir or os.environ.get("PIPER_VOICES_DIR") or Settings().data_dir / "voices")
        self._voices: dict[str, object] = {}
        self._lock = threading.Lock()

    def configured(self) -> tuple[bool, str]:
        try:
            import piper_tts  # noqa: F401
        except ImportError:
            return False, "piper-tts not installed (pip install piper-tts onnx)"
        n = len(list(self.dir.glob("*.onnx"))) if self.dir.is_dir() else 0
        return (True, f"{n} voices in {self.dir}") if n else (False, f"no voice files in {self.dir}")

    def health(self) -> ProviderHealth:
        ok, detail = self.configured()
        return ProviderHealth(ok, detail)  # voices are files, not registry models: nothing to compare

    def generate(self, call: ProviderCall, timeout: float) -> ProviderReply:
        raise GatewayError(C.unsupported_capability, "piper: speech only")

    def _voice(self, name: str):
        with self._lock:
            if name not in self._voices:
                path = self.dir / f"{name}.onnx"
                if not path.exists():
                    raise GatewayError(C.model_not_found, f"piper: voice file {path.name} is missing (python -m piper_tts.download_voices {name})")
                from piper_tts import PiperVoice

                self._voices[name] = PiperVoice.load(str(path), include_alignments=True)
            return self._voices[name]

    def speak(self, model: str, text: str, lang: str, voice: str, options: dict, timeout: float) -> SpeechReply:
        # ponytail: runs on the CPU in-process (~1 s per Arabic sentence); `timeout` is not enforced.
        name = options.get("voices", {}).get(f"{voice}_{lang}")
        if not name:
            raise GatewayError(C.unsupported_capability, f"piper: no '{voice}' voice for '{lang}'")
        try:
            chunks = list(self._voice(name).synthesize(text, include_alignments=True))
        except GatewayError:
            raise
        except Exception as e:
            raise GatewayError(C.provider_error, f"piper: synthesis failed ({type(e).__name__})")
        if not chunks:
            raise GatewayError(C.invalid_output, "piper: nothing to say")
        sr = chunks[0].sample_rate
        pcm, spans, aligned, t = [], [], True, 0
        for i, c in enumerate(chunks):
            if i:
                pcm.append(np.zeros(int(sr * GAP_S), np.float32))
                t += int(sr * GAP_S)
            if c.phoneme_alignments:
                spans += spoken_spans(c.phoneme_alignments, t)
            else:
                aligned = False
            pcm.append(c.audio_float_array)
            t += len(c.audio_float_array)
        audio = np.concatenate(pcm)
        ms = lambda samples: int(samples * 1000 / sr)  # noqa: E731
        words = written_words(text)
        if aligned and len(spans) == len(words):
            marks = [{"start_ms": ms(a), "end_ms": ms(b), "char_start": s, "char_end": e} for (a, b), (s, e) in zip(spans, words)]
        else:
            marks = spread_marks(text, ms(spans[0][0]) if spans else 0, ms(spans[-1][1]) if spans else ms(len(audio)))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        wav = buf.getvalue()
        pitch = options.get("pitch", {}).get(f"{voice}_{lang}", 1.0)
        if pitch != 1.0:  # a second character from the same voice: raise the pitch, keep the timing
            wav = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-af", f"asetrate={int(sr * pitch)},aresample={sr},atempo={1 / pitch:.5f}",
                                  "-f", "wav", "pipe:1"], input=wav, capture_output=True, check=True).stdout
        return SpeechReply(wav, "wav", ms(len(audio)), marks, marks_estimated=not (aligned and len(spans) == len(words)))

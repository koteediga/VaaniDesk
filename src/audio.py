import asyncio
import io
import logging
import math
import wave
from typing import List, Optional, Tuple

import numpy as np

from .config import Settings, settings

logger = logging.getLogger("vaniidesk.audio")

try:  # Optional production VAD path; the app still runs without it.
    import torch
    from silero_vad import load_silero_vad
except Exception:  # pragma: no cover - depends on local optional install
    torch = None
    load_silero_vad = None

try:
    import edge_tts
except Exception:  # pragma: no cover - depends on local install
    edge_tts = None


def pcm_to_wav(pcm: bytes, sample_rate: int = 16000) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return output.getvalue()


class VADBuffer:
    """Small real-time VAD endpointing buffer for 16-bit 16 kHz mono PCM."""

    def __init__(self, cfg: Settings = settings):
        self.sample_rate = cfg.sample_rate
        self.frame_size = 1024  # 32 ms at 16 kHz, required by Silero.
        self.endpoint_frames = max(1, int(cfg.vad_endpoint_seconds * self.sample_rate / self.frame_size))
        self.max_frames = max(1, int(cfg.vad_max_utterance_seconds * self.sample_rate / self.frame_size))
        self._pending = bytearray()
        self._utterance = bytearray()
        self._started = False
        self._trailing_silence = 0
        self.last_frame_speech = False
        self._model = self._load_model()

    def _load_model(self):
        if torch is None or load_silero_vad is None:
            logger.info("Silero VAD not installed; using RMS fallback VAD.")
            return None
        try:
            model = load_silero_vad()
            logger.info("Silero VAD loaded.")
            return model
        except Exception as exc:  # pragma: no cover
            logger.warning("Could not load Silero VAD (%s); using RMS fallback.", exc)
            return None

    def reset(self) -> None:
        self._pending.clear()
        self._utterance.clear()
        self._started = False
        self._trailing_silence = 0
        self.last_frame_speech = False

    def append(self, chunk: bytes) -> None:
        if chunk:
            self._pending.extend(chunk)

    def process(self) -> List[bytes]:
        utterances: List[bytes] = []
        while len(self._pending) >= self.frame_size:
            frame = bytes(self._pending[: self.frame_size])
            del self._pending[: self.frame_size]
            speech = self._is_speech(frame)
            self.last_frame_speech = speech
            if speech:
                self._started = True
                self._trailing_silence = 0
                self._utterance.extend(frame)
            elif self._started:
                self._utterance.extend(frame)
                self._trailing_silence += 1
                if self._trailing_silence >= self.endpoint_frames:
                    finalized = self._finalize()
                    if finalized:
                        utterances.append(finalized)
            if self._started and len(self._utterance) >= self.max_frames * self.frame_size:
                finalized = self._finalize()
                if finalized:
                    utterances.append(finalized)
        return utterances

    def _finalize(self) -> bytes:
        # Trim most endpointing silence while retaining a natural short tail.
        keep_tail = min(self._trailing_silence, 4) * self.frame_size
        end = len(self._utterance) - self._trailing_silence * self.frame_size + keep_tail
        data = bytes(self._utterance[: max(0, end)])
        self._utterance.clear()
        self._started = False
        self._trailing_silence = 0
        return data if len(data) >= self.frame_size * 4 else b""

    def _is_speech(self, frame: bytes) -> bool:
        samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.0
        if self._model is not None and torch is not None:
            try:
                tensor = torch.from_numpy(samples)
                probability = float(self._model(tensor, self.sample_rate).item())
                return probability >= 0.5
            except Exception as exc:  # pragma: no cover
                logger.debug("Silero frame failed, falling back to RMS: %s", exc)
        if len(samples) == 0:
            return False
        rms = math.sqrt(float(np.mean(np.square(samples))))
        peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
        return rms > 0.006 or peak > 0.11


class GeminiSTT:
    def __init__(self, cfg: Settings = settings):
        self.cfg = cfg
        self._client = None
        if cfg.gemini_api_key and not cfg.force_offline:
            try:
                from google import genai

                self._client = genai.Client(api_key=cfg.gemini_api_key)
            except Exception as exc:
                logger.warning("Gemini client unavailable: %s", exc)

    def available(self) -> bool:
        return self._client is not None

    def transcribe(self, pcm: bytes) -> Tuple[str, str]:
        if not self.available():
            raise RuntimeError("Voice service unavailable")
        wav_bytes = pcm_to_wav(pcm, self.cfg.sample_rate)
        from google.genai import types

        response = self._client.models.generate_content(
            model=self.cfg.gemini_stt_model,
            contents=[
                types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                "Transcribe this audio exactly. Return only the spoken text.",
            ],
        )
        text = (getattr(response, "text", "") or "").strip()
        return text, detect_language(text)


def detect_language(text: str) -> str:
    # Whisper performs true per-utterance detection. This is a safe local voice picker
    # for TTS if a response object does not expose language.
    if any("\u0900" <= ch <= "\u097F" for ch in text):
        return "hi"
    lowered = f" {text.lower()} "
    hindi_markers = [" kya ", " hai ", " hain ", " meri ", " mera ", " naam ", " haan ", " theek ", " batao ", " karo "]
    if any(marker in lowered for marker in hindi_markers):
        return "hi"
    return "en"


def tts_available() -> bool:
    return edge_tts is not None


async def synthesize_speech(text: str, language: str, cfg: Settings = settings, cancel_event: Optional[asyncio.Event] = None) -> bytes:
    if edge_tts is None:
        raise RuntimeError("edge-tts is not installed")
    voice = cfg.hi_voice if language == "hi" else cfg.en_voice
    communicate = edge_tts.Communicate(text=text, voice=voice)
    chunks: List[bytes] = []
    async for chunk in communicate.stream():
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError
        if chunk["type"] == "audio":
            chunks.append(chunk["data"])
    audio = b"".join(chunks)
    if not audio:
        raise RuntimeError("TTS returned no audio")
    return audio

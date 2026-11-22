"""Speech-to-text (Faster-Whisper) for VISHGUARD AI.

Used only when the user did not paste a transcript and auto-transcription is enabled.
Nothing is fabricated: if the ASR model or a dependency is missing, the real error is
returned to the pipeline and Stage 2 is marked failed/skipped.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from config.settings import get_settings

ASR_VERSION = "vishguard_asr_integration_v1"
ASR_LANGUAGE_CODES = {"Hindi": "hi", "English": "en"}  # "Other" -> auto-detect


class ASRUnavailable(RuntimeError):
    """ASR cannot run; message is the real reason."""


def _first_line(exc: BaseException) -> str:
    lines = str(exc).strip().splitlines()
    return f"{exc.__class__.__name__}: {lines[0] if lines else ''}"[:300]


class ASREngine:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model = None
        self._key: tuple | None = None
        self.error: str | None = None

    def config(self) -> dict:
        e = get_settings()
        return {"enabled": e.asr_enabled, "model_size": e.asr_model_size,
                "device": e.asr_device, "compute_type": e.asr_compute_type}

    def status(self) -> dict:
        cfg = self.config()
        try:
            import faster_whisper  # noqa: F401
            installed, err = True, None
        except Exception as exc:  # noqa: BLE001
            installed, err = False, _first_line(exc)
        return {**cfg, "package_installed": installed, "package_error": err,
                "loaded": self._model is not None, "load_error": self.error}

    def _ensure_model(self):
        cfg = self.config()
        key = (cfg["model_size"], cfg["device"], cfg["compute_type"])
        with self._lock:
            if self._model is not None and self._key == key:
                return self._model
            try:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(cfg["model_size"], device=cfg["device"],
                                           compute_type=cfg["compute_type"])
                self._key, self.error = key, None
            except Exception as exc:  # noqa: BLE001
                self._model, self._key = None, None
                self.error = _first_line(exc)
                raise ASRUnavailable(self.error) from exc
            return self._model

    def unload(self) -> None:
        with self._lock:
            self._model, self._key, self.error = None, None, None

    def transcribe(self, audio_path: str, language: str = "Hindi") -> dict:
        """Transcribe the WHOLE file (16 kHz mono). Returns text + language info."""
        if not get_settings().asr_enabled:
            raise ASRUnavailable("Speech-to-text is disabled (ASR_ENABLED=false).")
        path = Path(audio_path)
        if not path.is_file():
            raise FileNotFoundError(f"Audio not found: {path.name}")
        model = self._ensure_model()
        t0 = time.perf_counter()
        try:
            import librosa
            import numpy as np

            audio, _ = librosa.load(str(path), sr=16000, mono=True)
            audio = np.asarray(audio, dtype=np.float32)
            segments, info = model.transcribe(
                audio, language=ASR_LANGUAGE_CODES.get(language), beam_size=5, vad_filter=True)
            text = " ".join(s.text.strip() for s in segments).strip()
        except ASRUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ASRUnavailable(_first_line(exc)) from exc
        return {"transcript": text, "language": info.language,
                "language_probability": round(float(info.language_probability), 4),
                "model_size": get_settings().asr_model_size, "asr_version": ASR_VERSION,
                "processing_seconds": round(time.perf_counter() - t0, 2)}


_engine: ASREngine | None = None
_engine_lock = threading.Lock()


def get_asr() -> ASREngine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = ASREngine()
        return _engine

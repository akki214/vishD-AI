"""Upload validation: extension, size, signature, decodability, duration, safe storage."""
from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path

from config.settings import ALLOWED_EXTENSIONS


class ValidationError(ValueError):
    """User-facing validation problem (message is safe to display)."""


@dataclass(frozen=True)
class Limits:
    max_upload_mb: float
    max_seconds: float
    min_seconds: float


@dataclass
class AudioMeta:
    original_filename: str
    stored_filename: str
    path: Path
    file_extension: str
    size_bytes: int
    sha256: str
    duration_seconds: float
    sample_rate: int | None
    channels: int | None
    source: str = "upload"

    def db_row(self, keep_path: bool) -> dict:
        return {
            "original_filename": self.original_filename,
            "stored_filename": self.stored_filename,
            "stored_path": str(self.path) if keep_path else None,
            "file_extension": self.file_extension.lstrip("."),
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "duration_seconds": float(self.duration_seconds),
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "source": self.source,
        }


def safe_filename(name: str, max_len: int = 80) -> str:
    """Strip directories and unsafe characters; never returns an empty string."""
    base = re.split(r"[\\/]", name or "")[-1]
    stem = Path(base).stem
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:max_len]
    return stem or "audio"


def _signature_ok(ext: str, head: bytes) -> bool:
    if ext == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if ext == ".flac":
        return head[:4] == b"fLaC"
    if ext == ".ogg":
        return head[:4] == b"OggS"
    if ext == ".mp3":
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    return False


def probe_audio(path: Path) -> tuple[float, int | None, int | None]:
    """Return (duration_s, sample_rate, channels) by really decoding the header."""
    errors: list[str] = []
    try:
        import soundfile as sf

        info = sf.info(str(path))
        if info.samplerate and info.frames:
            return info.frames / info.samplerate, int(info.samplerate), int(info.channels)
    except ImportError:
        errors.append("soundfile not installed")
    except Exception as exc:  # noqa: BLE001
        errors.append(str(exc))
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as w:
                return w.getnframes() / w.getframerate(), w.getframerate(), w.getnchannels()
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    try:
        import librosa

        return float(librosa.get_duration(path=str(path))), None, None
    except Exception as exc:  # noqa: BLE001
        errors.append(str(exc))
    raise ValidationError("The file could not be decoded as audio. It may be corrupted or "
                          "not a real audio file.")


def validate_and_store(filename: str, data: bytes, limits: Limits, upload_dir: Path,
                       source: str = "upload") -> AudioMeta:
    """Validate raw bytes, then save to a unique safe path. Cleans up on any failure."""
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(f"Unsupported format '{ext or 'none'}'. Allowed: "
                              + ", ".join(e.lstrip('.').upper() for e in ALLOWED_EXTENSIONS) + ".")
    size = len(data)
    if size == 0:
        raise ValidationError("The file is empty.")
    if size > limits.max_upload_mb * 1024 * 1024:
        raise ValidationError(f"File is {size / 1048576:.1f} MB; the limit is "
                              f"{limits.max_upload_mb:g} MB (change it on the Settings page).")
    if not _signature_ok(ext, data[:16]):
        raise ValidationError(f"The content does not look like a valid {ext[1:].upper()} file "
                              "(file extension and real format do not match).")

    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}_{safe_filename(filename)}{ext}"
    path = upload_dir / stored_name
    with open(path, "xb") as fh:
        fh.write(data)
    try:
        duration, sr, ch = probe_audio(path)
        if duration < limits.min_seconds:
            raise ValidationError(f"Audio is too short ({duration:.2f}s). Minimum is "
                                  f"{limits.min_seconds:g}s.")
        if duration > limits.max_seconds:
            raise ValidationError(f"Audio is {duration:.0f}s long; the limit is "
                                  f"{limits.max_seconds:g}s (change it on the Settings page).")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return AudioMeta(
        original_filename=(filename or "audio")[-255:], stored_filename=stored_name, path=path,
        file_extension=ext, size_bytes=size, sha256=hashlib.sha256(data).hexdigest(),
        duration_seconds=float(duration), sample_rate=sr, channels=ch, source=source)

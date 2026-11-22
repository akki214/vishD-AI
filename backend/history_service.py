"""Business logic around prediction_history: building rows, recording failures,
unified deletion (record + legacy rows + audio), ground truth and controlled audio access."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from backend import audio_store, error_log
from backend.utils import short_error
from config.settings import ERROR_CATEGORIES, PHISHING_LABELS, VOICE_LABELS

log = logging.getLogger("vishguard.history")

_SOURCE_MAP = {"user": "manual", "asr": "asr", "none": "none"}


class HistoryNotFound(LookupError):
    """No record with this test id."""


# ------------------------------------------------------------------ rows
def categories_for(result: dict) -> list[str]:
    cats: list[str] = []
    if result.get("stage1_error") or result.get("stage2_error"):
        cats.append("model_failure")
    if ((result.get("details") or {}).get("asr") or {}).get("error"):
        cats.append("asr_failure")
    return cats


def _error_message(result: dict) -> str | None:
    parts = [result.get("stage1_error"), result.get("stage2_error"),
             ((result.get("details") or {}).get("asr") or {}).get("error")]
    msg = " | ".join(p for p in parts if p)
    return msg[:1000] or None


def build_history_row(test_id: str, audio: dict, result: dict, storage_key: str | None, consent: bool,
                      interface: str = "ui", extra_categories: list[str] | None = None,
                      extra_message: str | None = None, timestamp: datetime | None = None,
                      user_id: int | None = None) -> dict:
    """Map one pipeline result (+ audio metadata) onto a prediction_history row."""
    s1_label, s2_label = result.get("stage1_label"), result.get("stage2_label")
    voice_p = (result.get("stage1_prob_ai") if s1_label == "AI-generated"
               else result.get("stage1_prob_human") if s1_label == "human" else None)
    phish_p = (result.get("stage2_prob_phishing") if s2_label == "phishing_like"
               else result.get("stage2_prob_legitimate") if s2_label == "legitimate_like" else None)
    cats = categories_for(result) + [c for c in (extra_categories or []) if c not in categories_for(result)]
    message = " | ".join(m for m in (_error_message(result), extra_message) if m) or None
    status = result["status"]
    execution = "success" if status == "completed" else status
    if execution == "success" and "asr_failure" in cats:
        execution = "partial"  # transcription failed, so the transcript stage could not use real text
    return {
        "test_id": test_id, "user_id": user_id, "timestamp": timestamp or datetime.now(timezone.utc),
        "interface": interface,
        "source": audio.get("source"), "language": result.get("language"),
        "audio_filename": audio.get("original_filename"), "audio_storage_key": storage_key,
        "audio_format": audio.get("file_extension"), "audio_size": audio.get("size_bytes"),
        "duration_seconds": audio.get("duration_seconds"), "audio_sha256": audio.get("sha256"),
        "consent_to_store": bool(consent), "audio_deleted_at": None,
        "transcript": result.get("transcript_text"),
        "transcript_source": _SOURCE_MAP.get((result.get("details") or {}).get("transcript_source"), "none"),
        "voice_status": result.get("stage1_status"), "voice_prediction": s1_label,
        "voice_probability": voice_p, "voice_prob_ai": result.get("stage1_prob_ai"),
        "voice_model_version": result.get("stage1_model_version"),
        "phishing_status": result.get("stage2_status"), "phishing_prediction": s2_label,
        "phishing_probability": phish_p, "phishing_prob_phishing": result.get("stage2_prob_phishing"),
        "phishing_model_version": result.get("stage2_model_version"),
        "processing_time": (result.get("processing_ms") or 0) / 1000.0,
        "execution_status": execution,
        "error_categories": cats, "error_message": message,
        "warnings": result.get("warnings") or [], "demo_mode": bool(result.get("demo_mode")),
    }


def record_failure(test_id: str, filename: str | None, size: int | None, category: str, message: str,
                   language: str | None = None, source: str | None = "upload", interface: str = "ui",
                   processing_time: float | None = None, user_id: int | None = None) -> bool:
    """Store a run that never produced predictions (e.g. invalid upload, crash). Never raises.
    If the database itself is unreachable the event goes to logs/error_events.jsonl instead."""
    if category not in ERROR_CATEGORIES:
        category = "other"
    ext = (filename or "").rsplit(".", 1)[-1].lower() if filename and "." in filename else None
    row = {"test_id": test_id, "user_id": user_id, "timestamp": datetime.now(timezone.utc), "interface": interface,
           "source": source if source in ("upload", "microphone") else None, "language": language,
           "audio_filename": (filename or "")[-255:] or None, "audio_format": ext[:10] if ext else None,
           "audio_size": size, "consent_to_store": False, "transcript_source": "none",
           "processing_time": processing_time, "execution_status": "failed",
           "error_categories": [category], "error_message": (message or "")[:1000], "warnings": []}
    try:
        from database import analytics_repository

        analytics_repository.save_history(row)
        return True
    except Exception as exc:  # noqa: BLE001
        log.error("Could not record failed run %s: %s", test_id, short_error(exc))
        error_log.record("database_error", f"Could not save failed run: {short_error(exc)}", test_id=test_id,
                         original_category=category)
        return False


# --------------------------------------------------------------- audio
def audio_state(row: dict) -> str:
    """'retained' (file present) | 'missing' (record points to a file that is gone) |
    'deleted' (removed on purpose) | 'not_retained' (never stored: no consent / storage off)."""
    key = row.get("audio_storage_key")
    if key:
        return "retained" if audio_store.exists(key) else "missing"
    return "deleted" if row.get("audio_deleted_at") else "not_retained"


def locate_audio(test_id: str, user_id: int | None = None):
    """(absolute Path, content_type, download_name) for one test. Raises HistoryNotFound
    (also when `user_id` is given and the test belongs to someone else),
    audio_store.AudioMissingError (no file) or audio_store.AudioAccessError (bad key)."""
    from database import analytics_repository

    row = analytics_repository.get_history(test_id, user_id)
    if not row:
        raise HistoryNotFound(test_id)
    key = row.get("audio_storage_key")
    if not key:
        raise audio_store.AudioMissingError("No recording was kept for this test.")
    path = audio_store.resolve(key)
    if not path.is_file():
        raise audio_store.AudioMissingError("The audio file is missing from storage.")
    ext = row.get("audio_format") or key.rsplit(".", 1)[-1]
    return path, audio_store.content_type(ext), f"{test_id}.{ext}"


def load_audio(test_id: str, user_id: int | None = None) -> tuple[bytes, str, str]:
    path, ctype, name = locate_audio(test_id, user_id)
    return path.read_bytes(), ctype, name


def verify_audio(test_id: str, user_id: int | None = None) -> dict:
    from database import analytics_repository

    row = analytics_repository.get_history(test_id, user_id)
    if not row:
        raise HistoryNotFound(test_id)
    if not row.get("audio_storage_key"):
        raise audio_store.AudioMissingError("No recording was kept for this test.")
    return audio_store.verify_integrity(row["audio_storage_key"], row.get("audio_sha256"))


# ------------------------------------------------------------- deletion
def delete_test(test_id: str, user_id: int | None = None) -> dict:
    """Remove the record everywhere (prediction_history + legacy tables) and securely delete the audio.
    The database is changed first (atomic); the file is removed afterwards. If the file removal
    fails the file is reported as an orphan (visible on the Error Analysis page)."""
    from database import analytics_repository

    res = analytics_repository.delete_test(test_id, user_id)
    if not res["found"]:
        raise HistoryNotFound(test_id)
    removed = audio_store.secure_delete(res["storage_key"])
    if res["storage_key"] and not removed and audio_store.exists(res["storage_key"]):
        log.error("Record %s deleted but its audio file could not be removed", test_id)
        error_log.record("other", "Audio file could not be removed after record deletion", test_id=test_id)
    legacy_removed = False
    if res["legacy_path"]:  # legacy rows may point at a file outside the storage root
        try:
            from pathlib import Path

            p = Path(res["legacy_path"])
            if p.is_file() and not res["storage_key"]:
                p.unlink()
                legacy_removed = True
        except OSError as exc:
            log.warning("Legacy audio file not removed: %s", exc)
    return {"test_id": test_id, "record_deleted": True, "audio_deleted": bool(removed or legacy_removed)}


def delete_audio(test_id: str, user_id: int | None = None) -> dict:
    from database import analytics_repository

    row = analytics_repository.get_history(test_id, user_id)
    if not row:
        raise HistoryNotFound(test_id)
    key = row.get("audio_storage_key")
    if not key:
        raise audio_store.AudioMissingError("No recording is stored for this test.")
    removed = audio_store.secure_delete(key)
    analytics_repository.clear_audio(test_id, user_id)
    return {"test_id": test_id, "audio_deleted": removed, "record_kept": True}


# --------------------------------------------------------- ground truth
def set_ground_truth(test_id: str, voice: str | None, phishing: str | None, note: str | None = None,
                     user_id: int | None = None) -> None:
    from database import analytics_repository

    if voice is not None and voice not in VOICE_LABELS:
        raise ValueError(f"true voice label must be one of {list(VOICE_LABELS)}")
    if phishing is not None and phishing not in PHISHING_LABELS:
        raise ValueError(f"true phishing label must be one of {list(PHISHING_LABELS)}")
    if not analytics_repository.set_ground_truth(test_id, voice, phishing, (note or "").strip()[:500] or None,
                                              user_id):
        raise HistoryNotFound(test_id)

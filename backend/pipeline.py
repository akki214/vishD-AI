"""End-to-end analysis pipeline:
validate → save temp file → diagnostics → Stage 1 → (Stage 2 if transcript) → PostgreSQL.
"""
from __future__ import annotations

import logging
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from backend import audio_store, error_log, history_service, risk as risk_mod, runtime_settings
from backend.asr import get_asr
from backend.inference import ModelRegistry, get_registry
from backend.preprocessing import analyze_signal
from backend.validation import Limits, ValidationError, validate_and_store
from config.settings import APP_VERSION, MAX_TRANSCRIPT_CHARS, get_settings
from backend.utils import short_error

log = logging.getLogger("vishguard.pipeline")

INTERPRETATION = (
    "These are two separate model estimates. An AI-generated voice does not automatically "
    "mean phishing, and a human-like voice does not establish legitimacy."
)
STAGE2_SKIPPED_TEXT = "Not run — transcript unavailable."


def new_analysis_id() -> str:
    return f"VG-{datetime.now(timezone.utc):%Y%m%d}-{secrets.token_hex(3).upper()}"


def _status(s1: str, s2: str) -> str:
    if s1 == "completed" and s2 in ("completed", "skipped"):
        return "completed"
    if s1 == "completed" or s2 == "completed":
        return "partial"
    return "failed"


def analyze_audio(filename: str, data: bytes, language: str, transcript: str | None = None,
                  source: str = "upload", demo: bool = False,
                  rt: runtime_settings.RuntimeSettings | None = None,
                  registry: ModelRegistry | None = None, persist: bool = True,
                  auto_transcribe: bool = False, asr=None, store_audio: bool = False,
                  interface: str = "ui", failure_category: str = "other", user_id: int | None = None) -> dict:
    """Run the full pipeline. If no transcript is given and auto_transcribe is True, the audio
    is transcribed with Faster-Whisper first (source recorded as "asr"). Raises ValidationError for bad input; model failures are
    recorded per stage (never silently replaced). Returns the saved row (or in-memory
    result with saved=False if PostgreSQL could not be reached).

    Analytics: every persisted run (also invalid uploads and crashes) gets a prediction_history row.
    The original recording is kept in controlled audio storage only when BOTH the global setting
    ``rt.keep_audio_files`` is on AND the caller passes ``store_audio=True`` (speaker consent).
    ``user_id`` is the account that owns the saved records (None = no owner, e.g. the API)."""
    t0 = time.perf_counter()
    env = get_settings()
    if rt is None:
        rt, _ = runtime_settings.load()
    registry = registry or get_registry()
    test_id = new_analysis_id()

    try:
        meta = validate_and_store(
            filename, data, Limits(rt.max_upload_mb, rt.max_audio_seconds, rt.min_audio_seconds),
            env.upload_dir, source=source)
    except ValidationError as exc:
        if persist:
            history_service.record_failure(test_id, filename, len(data), "invalid_audio", str(exc),
                                           language=language, source=source, interface=interface,
                                           user_id=user_id)
        raise
    stored_key: str | None = None
    stored_path: Path | None = None
    store_error: str | None = None
    warnings_out: list[str] = []
    details: dict = {"app_version": APP_VERSION, "interpretation": INTERPRETATION}
    try:
        sr, max_s = registry.audio_front_end()
        diag = analyze_signal(str(meta.path), sr, max_s, meta.duration_seconds)
        warnings_out += diag.pop("warnings", [])
        details["preprocessing"] = diag
        if language != "Hindi":
            warnings_out.append(
                f"Selected language is {language}. The supplied models were trained on Hindi "
                "data, so results for other languages are out-of-distribution.")
        if demo:
            warnings_out.append("DEMO MODE: sample input was used. Model outputs are still real.")

        # ---------------- Stage 1
        r = {"stage1_status": "failed", "stage1_label": None, "stage1_class": None,
             "stage1_prob_human": None, "stage1_prob_ai": None,
             "stage1_model_version": None, "stage1_error": None}
        try:
            s1 = registry.run_stage1(str(meta.path))
            r.update(stage1_status="completed", stage1_label=s1["label"], stage1_class=s1["class"],
                     stage1_prob_human=s1["prob_human"], stage1_prob_ai=s1["prob_ai"],
                     stage1_model_version=s1["model_version"])
            details["features"] = s1["features"]
            details["stage1_limitations"] = s1["limitations"]
        except Exception as exc:  # noqa: BLE001
            r["stage1_error"] = short_error(exc)
            warnings_out.append(f"Stage 1 failed: {r['stage1_error']}")
            log.warning("Stage 1 failed: %s", r["stage1_error"])

        # ---------------- Stage 2
        text_in = (transcript or "").strip()
        details["transcript_source"] = "user" if text_in else "none"
        if not text_in and auto_transcribe:
            try:
                asr_out = (asr or get_asr()).transcribe(str(meta.path), language)
                details["asr"] = {k: v for k, v in asr_out.items() if k != "transcript"}
                text_in = asr_out["transcript"].strip()
                if text_in:
                    details["transcript_source"] = "asr"
                    warnings_out.append(
                        "Transcript was generated automatically by Faster-Whisper "
                        f"({asr_out['model_size']}) and may contain recognition errors.")
                else:
                    warnings_out.append("Speech-to-text ran but produced no transcript (no speech detected).")
            except Exception as exc:  # noqa: BLE001
                details["asr"] = {"error": short_error(exc)}
                warnings_out.append(f"Speech-to-text failed: {short_error(exc)}")
                log.warning("ASR failed: %s", short_error(exc))
        r.update(stage2_status="skipped", stage2_label=None, stage2_class=None,
                 stage2_prob_phishing=None, stage2_prob_legitimate=None,
                 stage2_model_version=None, stage2_error=None)
        if not text_in:
            warnings_out.append(f"Stage 2: {STAGE2_SKIPPED_TEXT}")
        else:
            if len(text_in) > MAX_TRANSCRIPT_CHARS:
                text_in = text_in[:MAX_TRANSCRIPT_CHARS]
                warnings_out.append(f"Transcript truncated to {MAX_TRANSCRIPT_CHARS} characters.")
            try:
                s2 = registry.run_stage2(text_in)
                r.update(stage2_status="completed", stage2_label=s2["label"],
                         stage2_class=s2["class"], stage2_prob_phishing=s2["prob_phishing"],
                         stage2_prob_legitimate=s2["prob_legitimate"],
                         stage2_model_version=s2["model_version"])
                details["stage2_warning"] = s2["warning"]
            except Exception as exc:  # noqa: BLE001
                r.update(stage2_status="failed", stage2_error=short_error(exc))
                warnings_out.append(f"Stage 2 failed: {r['stage2_error']}")
                log.warning("Stage 2 failed: %s", r["stage2_error"])

        # ---------------- combined phishing risk (rule engine + Stage 2 ML + Stage 1 voice)
        try:
            risk_out = risk_mod.assess_transcript(
                text_in or None, r["stage2_prob_phishing"], r["stage1_prob_ai"], r["stage1_label"],
                keep_evidence=bool(rt.store_transcripts))
        except Exception as exc:  # noqa: BLE001 - the rule layer must never break the main pipeline
            risk_out = None
            warnings_out.append(f"Phishing rule analysis failed: {short_error(exc)}")
            log.warning("Risk assessment failed: %s", short_error(exc))
        details["risk"] = risk_out

        # ---------------- original recording -> controlled storage (only with consent)
        want_store = bool(persist and store_audio and rt.keep_audio_files)
        if want_store:
            try:
                stored_key, stored_path = audio_store.store_file(
                    meta.path, test_id, meta.file_extension, expected_sha256=meta.sha256)
            except Exception as exc:  # noqa: BLE001
                store_error = short_error(exc)
                warnings_out.append(f"The original recording could not be stored: {store_error}")
                log.error("Audio storage failed for %s: %s", test_id, store_error)
        elif persist and store_audio and not rt.keep_audio_files:
            warnings_out.append("Audio storage is switched off in Settings, so the recording was not kept.")
        elif persist and not store_audio:
            warnings_out.append("No storage consent was given, so the recording was analysed and then deleted.")

        audio_row = meta.db_row(False)
        audio_row["stored_path"] = str(stored_path) if stored_path else None
        result = {
            "analysis_id": test_id, "language": language,
            "status": _status(r["stage1_status"], r["stage2_status"]), **r,
            "transcript_provided": bool(text_in),
            "transcript_text": text_in if (text_in and rt.store_transcripts) else None,
            "transcript_chars": len(text_in),
            "warnings": warnings_out, "details": details,
            "processing_ms": int((time.perf_counter() - t0) * 1000), "demo_mode": bool(demo),
        }
        out = dict(result)
        out.update(audio_row)
        out.update(created_at=datetime.now(timezone.utc), saved=False, save_error=None,
                   test_id=test_id, audio_storage_key=stored_key, risk=risk_out)

        if persist:
            try:
                from database import repository

                history = history_service.build_history_row(
                    test_id, audio_row, result, stored_key, consent=bool(store_audio), interface=interface,
                    extra_categories=["missing_audio"] if store_error else None,
                    extra_message=f"Audio not stored: {store_error}" if store_error else None,
                    user_id=user_id)
                repository.save_analysis(audio_row, result, history=history, user_id=user_id)
                saved = repository.get_analysis(result["analysis_id"], user_id)  # real round-trip
                if saved:
                    out = {**saved, "saved": True, "save_error": None, "test_id": test_id,
                           "audio_storage_key": stored_key, "risk": risk_out}
            except Exception as exc:  # noqa: BLE001
                out["save_error"] = short_error(exc)
                log.error("Could not save analysis: %s", out["save_error"])
                error_log.record("database_error", f"Could not save analysis: {out['save_error']}",
                                 test_id=test_id)
                if stored_key:  # no record can point at this file -> do not leave an orphan
                    audio_store.secure_delete(stored_key)
                    out["audio_storage_key"] = None
                    out["stored_path"] = None
        return out
    except Exception as exc:  # noqa: BLE001 - unexpected crash: record it, then let the caller see it
        if persist:
            history_service.record_failure(
                test_id, filename, len(data), failure_category, f"{type(exc).__name__}: {short_error(exc)}",
                language=language, source=source, interface=interface,
                processing_time=time.perf_counter() - t0, user_id=user_id)
            if stored_key:
                audio_store.secure_delete(stored_key)
        raise
    finally:
        Path(meta.path).unlink(missing_ok=True)  # uploads/ is only a staging area

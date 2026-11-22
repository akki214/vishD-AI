"""Optional FastAPI service sharing the SAME pipeline and database as the Streamlit UI.

Run:  uvicorn api.main:app --host 127.0.0.1 --port 8000      (docs at /docs)
Set API_KEY in .env to require an `X-API-Key` header. Bind to localhost unless you add
proper authentication / TLS.
"""
from __future__ import annotations

import hmac
import os

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from api.analytics import router as analytics_router
from backend import batch, batch_analytics, error_log, pipeline, reports, runtime_settings
from backend.inference import get_registry
from backend.validation import ValidationError
from config.settings import APP_NAME, APP_VERSION, LANGUAGES
from database import repository
from database.connection import check_connection

app = FastAPI(title=f"{APP_NAME} API", version=APP_VERSION, description="Upload audio (+ optional transcript; if empty it is auto-transcribed) and get separate voice-authenticity "
        "and transcript-risk estimates. Results are saved to PostgreSQL.")


app.include_router(analytics_router)


@app.exception_handler(SQLAlchemyError)
async def _database_error(request: Request, exc: SQLAlchemyError):
    msg = str(getattr(exc, "orig", None) or exc).strip().splitlines()[0][:200]
    error_log.record("database_error", msg, endpoint=request.url.path)
    return JSONResponse(status_code=503, content={"detail": "The database is currently unavailable."})


@app.exception_handler(Exception)
async def _unexpected_error(request: Request, exc: Exception):
    error_log.record("api_failure", f"{type(exc).__name__}: {str(exc)[:200]}", endpoint=request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


def require_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = os.environ.get("API_KEY", "")
    if expected and not hmac.compare_digest(x_api_key or "", expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


@app.get("/health")
def health():
    db = check_connection()
    models = get_registry().status()
    return {"status": "ready" if db["ok"] and all(m["loaded"] for m in models) else "degraded",
            "database": {"ok": db["ok"], "error": db["error"], "schema_ready": db["schema_ready"]},
            "models": [{"stage": m["key"], "loaded": m["loaded"], "error": m["error"]} for m in models]}


@app.post("/analyze", dependencies=[Depends(require_key)])
def analyze(file: UploadFile = File(...), language: str = Form("Hindi"), transcript: str = Form(""),
            auto_transcribe: bool = Form(True), consent_to_store: bool = Form(False)):
    """`consent_to_store=true` confirms the speaker agreed that the original recording is kept in the
    controlled audio storage (needed for audio playback in the Analytics Dashboard)."""
    if language not in LANGUAGES:
        raise HTTPException(422, f"language must be one of {LANGUAGES}")
    rt, _ = runtime_settings.load()
    data = file.file.read(int(rt.max_upload_mb * 1024 * 1024) + 1)
    try:
        row = pipeline.analyze_audio(file.filename or "audio", data, language, transcript, rt=rt,
                                     auto_transcribe=auto_transcribe, store_audio=consent_to_store,
                                     interface="api", failure_category="api_failure")
    except ValidationError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"saved": row.get("saved"), "save_error": row.get("save_error"), "test_id": row["analysis_id"],
            "audio_stored": bool(row.get("audio_storage_key")), **reports.result_dict(row)}


@app.get("/analyses", dependencies=[Depends(require_key)])
def list_analyses(limit: int = 25, offset: int = 0):
    rows = repository.list_analyses({}, min(max(limit, 1), 200), max(offset, 0))
    return {"total": repository.count_analyses({}), "items": [reports.result_dict(r) for r in rows]}


@app.get("/analyses/{analysis_id}", dependencies=[Depends(require_key)])
def get_analysis(analysis_id: str):
    row = repository.get_analysis(analysis_id)
    if not row:
        raise HTTPException(404, "Analysis not found.")
    return reports.result_dict(row)


MAX_API_BATCH_FILES = 100


@app.post("/analyze/batch", dependencies=[Depends(require_key)])
def analyze_batch(files: list[UploadFile] = File(...), language: str = Form("Hindi"),
                  auto_transcribe: bool = Form(False), persist: bool = Form(True), workers: int = Form(2)):
    """Analyse many recordings in one request (audio files and/or ZIPs; `.txt` / `transcripts.csv` files in the same
    request are matched to audio by file name). Returns one result per file (invalid files are reported, not fatal),
    a batch summary and plain-language findings. Each call gets a combined phishing risk (rules + ML + voice)."""
    if language not in LANGUAGES:
        raise HTTPException(422, f"language must be one of {LANGUAGES}")
    if len(files) > MAX_API_BATCH_FILES * 2:
        raise HTTPException(413, f"Too many files in one request (max {MAX_API_BATCH_FILES} audio files).")
    rt, _ = runtime_settings.load()
    limit = int(rt.max_upload_mb * 1024 * 1024) + 1
    uploads = [(f.filename or "audio", f.file.read(limit)) for f in files]
    col = batch.collect_inputs(uploads, max_files=MAX_API_BATCH_FILES)
    if not col.items:
        raise HTTPException(400, "No analysable audio files were found. " + " ".join(col.problems[:3]))
    rows = batch.run_batch(col.items, language, rt=rt, auto_transcribe=auto_transcribe, persist=persist,
                           workers=workers, interface="api")
    df = batch_analytics.to_frame(rows)
    summary = batch_analytics.summary(df)
    slim = [{k: v for k, v in r.items() if k not in ("envelope", "highlights")} for r in rows]
    return {"summary": summary, "insights": batch_analytics.insights(df, summary), "results": slim,
            "skipped_duplicates": col.duplicates, "problems": col.problems, "notes": col.notes}

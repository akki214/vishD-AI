"""Analytics endpoints (read-only dashboard data, audio access, exports, deletion).

Security
* Always authenticated: send `X-API-Key`. If no key is configured the whole router answers 503
  (fail closed) because it exposes transcripts and recordings.
* `API_KEY`        -> reader  : overview, history, audio playback, exports
* `ADMIN_API_KEY`  -> admin   : + audio download, delete, ground truth, evaluation import
  (If ADMIN_API_KEY is not set, holders of API_KEY are admins.)
* Audio is only ever streamed through an authenticated request - there are no public URLs.
"""
from __future__ import annotations

import hmac
import os
import re
from datetime import date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from backend import analytics_reports as reports
from backend import analytics_service as service
from backend import audio_store, history_service
from backend.evaluation import EvaluationError, parse_import
from backend.utils import local_tz
from config.settings import ERROR_CATEGORIES, PHISHING_LABELS, VOICE_LABELS
from database import analytics_repository as repo

TEST_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{2,31}$"
router = APIRouter(prefix="/analytics", tags=["analytics"])


# ------------------------------------------------------------------ auth
def _role(x_api_key: str | None = Header(default=None)) -> str:
    reader, admin = os.environ.get("API_KEY", ""), os.environ.get("ADMIN_API_KEY", "")
    if not reader and not admin:
        raise HTTPException(503, "Analytics API is disabled: set API_KEY (and optionally ADMIN_API_KEY) in .env.")
    key = x_api_key or ""
    if admin and hmac.compare_digest(key, admin):
        return "admin"
    if reader and hmac.compare_digest(key, reader):
        return "reader" if admin else "admin"
    raise HTTPException(401, "Invalid or missing API key.", headers={"WWW-Authenticate": "ApiKey"})


def reader_access(role: str = Depends(_role)) -> str:
    return role


def admin_access(role: str = Depends(_role)) -> str:
    if role != "admin":
        raise HTTPException(403, "This action needs the admin API key.")
    return role


# --------------------------------------------------------------- filters
def build_filters(date_from=None, date_to=None, voice=None, phishing=None, status=None,
                  error_category=None, search=None) -> dict:
    """Validate and convert query filters into repository filters (local-time day boundaries)."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "date_from must not be after date_to.")
    tz = local_tz()
    return {
        "date_from": datetime.combine(date_from, time.min, tzinfo=tz) if date_from else None,
        "date_to": datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=tz) if date_to else None,
        "voice": voice, "phishing": phishing, "statuses": status, "error_category": error_category,
        "search": search.strip() if search and search.strip() else None}


class Filters:
    """Shared, validated query filters (FastAPI dependency)."""

    def __init__(
        self,
        date_from: date | None = Query(None, description="Inclusive, YYYY-MM-DD (server local time)"),
        date_to: date | None = Query(None, description="Inclusive, YYYY-MM-DD"),
        voice: list[Literal["human", "AI-generated"]] | None = Query(None),
        phishing: list[Literal["legitimate_like", "phishing_like", "not_run"]] | None = Query(None),
        status: list[Literal["success", "partial", "failed"]] | None = Query(None),
        error_category: Literal[ERROR_CATEGORIES] | None = Query(None),  # type: ignore[valid-type]
        search: str | None = Query(None, max_length=100),
    ):
        self.value = build_filters(date_from, date_to, voice, phishing, status, error_category, search)


def _public(row: dict) -> dict:
    """API view of a history row: no internal storage key, plus audio state/url."""
    out = {k: v for k, v in row.items() if k != "audio_storage_key"}
    out["audio_state"] = history_service.audio_state(row)
    out["audio_url"] = (f"/analytics/history/{row['test_id']}/audio"
                        if out["audio_state"] == "retained" else None)
    return out


def _check_id(test_id: str) -> str:
    if not re.match(TEST_ID_PATTERN, test_id):
        raise HTTPException(422, "Invalid test id format.")
    return test_id


# ------------------------------------------------------------- dashboard
@router.get("/overview", summary="KPI cards")
def get_overview(f: Filters = Depends(), _: str = Depends(reader_access)):
    return service.overview(f.value)


@router.get("/predictions", summary="Distributions, activity over time and processing-time statistics")
def get_predictions(f: Filters = Depends(), _: str = Depends(reader_access)):
    return service.predictions(f.value)


@router.get("/history", summary="Searchable, filterable, paginated testing history")
def get_history(
    f: Filters = Depends(), page: int = Query(1, ge=1, le=100000), page_size: int = Query(25, ge=1, le=100),
    sort: Literal["timestamp", "processing_time", "voice_probability", "phishing_probability",
                  "duration_seconds"] = "timestamp",
    order: Literal["asc", "desc"] = "desc", _: str = Depends(reader_access),
):
    total = repo.count_history(f.value)
    rows = repo.list_history(f.value, page_size, (page - 1) * page_size, sort, order == "desc")
    return {"total": total, "page": page, "page_size": page_size,
            "pages": max(1, -(-total // page_size)), "items": [_public(r) for r in rows]}


@router.get("/history/{test_id}", summary="One complete test record")
def get_history_item(test_id: str = Depends(_check_id), _: str = Depends(reader_access)):
    row = repo.get_history(test_id)
    if not row:
        raise HTTPException(404, "Test record not found.")
    return _public(row)


@router.get("/history/{test_id}/audio", summary="Stream (or download) the original recording")
def get_audio(test_id: str = Depends(_check_id), download: bool = False, role: str = Depends(reader_access)):
    if download and role != "admin":
        raise HTTPException(403, "Downloading recordings needs the admin API key.")
    try:
        path, ctype, name = history_service.locate_audio(test_id)
    except history_service.HistoryNotFound:
        raise HTTPException(404, "Test record not found.") from None
    except audio_store.AudioMissingError as exc:
        raise HTTPException(404, str(exc)) from None
    except audio_store.AudioAccessError:
        raise HTTPException(403, "Stored audio reference is invalid.") from None
    disposition = "attachment" if download else "inline"
    return FileResponse(path, media_type=ctype, filename=name, content_disposition_type=disposition,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.delete("/history/{test_id}", summary="Delete a test record and securely delete its audio")
def delete_history_item(test_id: str = Depends(_check_id), _: str = Depends(admin_access)):
    try:
        return history_service.delete_test(test_id)
    except history_service.HistoryNotFound:
        raise HTTPException(404, "Test record not found.") from None


@router.delete("/history/{test_id}/audio", summary="Securely delete only the recording (record is kept)")
def delete_history_audio(test_id: str = Depends(_check_id), _: str = Depends(admin_access)):
    try:
        return history_service.delete_audio(test_id)
    except history_service.HistoryNotFound:
        raise HTTPException(404, "Test record not found.") from None
    except audio_store.AudioMissingError as exc:
        raise HTTPException(404, str(exc)) from None


class GroundTruth(BaseModel):
    true_voice_label: Literal["human", "AI-generated"] | None = None
    true_phishing_label: Literal["legitimate_like", "phishing_like"] | None = None
    note: str | None = Field(None, max_length=500)


@router.put("/history/{test_id}/ground-truth", summary="Attach verified ground-truth labels (null clears them)")
def put_ground_truth(body: GroundTruth, test_id: str = Depends(_check_id), _: str = Depends(admin_access)):
    try:
        history_service.set_ground_truth(test_id, body.true_voice_label, body.true_phishing_label, body.note)
    except history_service.HistoryNotFound:
        raise HTTPException(404, "Test record not found.") from None
    return _public(repo.get_history(test_id))


# -------------------------------------------------------- model evaluation
@router.get("/model-evaluation", summary="Formal evaluation results (separate from live predictions)")
def get_model_evaluation(_: str = Depends(reader_access)):
    return service.model_evaluation()


@router.post("/model-evaluation", summary="Import verified evaluation results (admin)", status_code=201)
def post_model_evaluation(payload: dict, _: str = Depends(admin_access)):
    try:
        rows = parse_import(payload)
    except EvaluationError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"imported": [repo.upsert_evaluation(r) for r in rows]}


# ----------------------------------------------------------------- errors
@router.get("/errors", summary="Error analysis")
def get_errors(f: Filters = Depends(), _: str = Depends(reader_access)):
    return service.errors(f.value)


# ---------------------------------------------------------------- exports
@router.get("/export", summary="CSV export of the testing history (honours the same filters)")
def export_history(f: Filters = Depends(), _: str = Depends(reader_access)):
    data = reports.history_csv(repo.export_rows(f.value))
    return Response(data, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="vishguard_history_{datetime.now():%Y%m%d_%H%M%S}.csv"',
        "Cache-Control": "private, no-store"})


@router.get("/report", summary="Date-range analytics report or model-evaluation report")
def report(kind: Literal["period", "evaluation"] = "period", fmt: Literal["csv", "pdf", "json"] = "pdf",
           date_from: date | None = None, date_to: date | None = None, _: str = Depends(reader_access)):
    if kind == "evaluation":
        ev = service.model_evaluation()
        if fmt == "csv":
            raise HTTPException(422, "The evaluation report is available as pdf or json.")
        data = reports.evaluation_pdf(ev) if fmt == "pdf" else reports.evaluation_json(ev)
        name, media = f"vishguard_model_evaluation.{fmt}", ("application/pdf" if fmt == "pdf" else "application/json")
    else:
        if fmt == "json":
            raise HTTPException(422, "The period report is available as pdf or csv.")
        today = datetime.now(local_tz()).date()
        start, end = date_from or today - timedelta(days=29), date_to or today
        if start > end:
            raise HTTPException(422, "date_from must not be after date_to.")
        flt = build_filters(start, end)
        ov, daily, err = service.overview(flt), repo.activity(flt, "day"), service.errors(flt)
        data = (reports.period_pdf if fmt == "pdf" else reports.period_csv)(start, end, ov, daily, err)
        name, media = f"vishguard_report_{start}_{end}.{fmt}", ("application/pdf" if fmt == "pdf" else "text/csv")
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                    "Cache-Control": "private, no-store"})


__all__ = ["router", "VOICE_LABELS", "PHISHING_LABELS"]

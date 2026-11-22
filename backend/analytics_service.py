"""Dashboard data builders shared by the Streamlit pages and the FastAPI endpoints.

Everything is computed from stored records (prediction_history / model_evaluations).
Live prediction statistics and formal model-evaluation results are kept in separate functions
on purpose and are never combined.
"""
from __future__ import annotations

import numpy as np

from backend import audio_store, error_log
from config.settings import ERROR_CATEGORIES
from database import analytics_repository as repo

ERROR_LABELS = {
    "invalid_audio": "Invalid audio uploads", "missing_audio": "Missing audio files",
    "asr_failure": "ASR failures", "model_failure": "Model execution failures",
    "api_failure": "API failures", "database_error": "Database errors", "other": "Other / unexpected",
}


def overview(filters: dict | None = None) -> dict:
    o = repo.overview(filters)
    total = o["total"]
    o["success_rate"] = (o["success"] / total) if total else None
    o["failure_rate"] = (o["failed"] / total) if total else None
    return o


def processing_histogram(values: list[float], bins: int = 12) -> dict:
    if not values:
        return {"edges": [], "counts": []}
    counts, edges = np.histogram(np.asarray(values, dtype=float), bins=min(bins, max(1, len(set(values)))))
    return {"edges": [round(float(e), 4) for e in edges], "counts": [int(c) for c in counts]}


def predictions(filters: dict | None = None) -> dict:
    """Distributions + time series for the live prediction charts."""
    o = overview(filters)
    times = repo.processing_times(filters)
    return {
        "voice": {"human": o["human_voice"], "ai_generated": o["ai_voice"]},
        "transcript": {"legitimate_like": o["legitimate"], "phishing_like": o["phishing"],
                       "not_run": o["transcript_not_run"]},
        "execution": {"success": o["success"], "partial": o["partial"], "failed": o["failed"]},
        "activity_daily": repo.activity(filters, "day"),
        "activity_weekly": repo.activity(filters, "week"),
        "processing_time": {
            "count": len(times), "average": o["avg_processing_time"], "median": o["median_processing_time"],
            "p95": o["p95_processing_time"], "min": o["min_processing_time"], "max": o["max_processing_time"],
            "histogram": processing_histogram(times),
        },
    }


def storage_health(user_id: int | None = None) -> dict:
    """Missing and orphaned audio files (compares the database with the storage directory).
    With `user_id` only that user's own recordings are examined: orphans and whole-disk usage are
    system-wide facts that belong to administrators, so they are not reported to normal users."""
    rows = repo.audio_keys(user_id=user_id)
    missing = [r["test_id"] for r in rows if not audio_store.exists(r["audio_storage_key"])]
    if user_id is not None:
        present = [r for r in rows if r["test_id"] not in set(missing)]
        return {"records_with_audio": len(rows), "missing_test_ids": missing, "orphan_keys": [],
                "files_on_disk": len(present), "bytes_on_disk": int(sum(r.get("audio_size") or 0 for r in present))}
    on_disk = set(audio_store.list_keys())
    orphans = sorted(on_disk - repo.all_storage_keys())
    usage = audio_store.usage()
    return {"records_with_audio": len(rows), "missing_test_ids": missing, "orphan_keys": orphans,
            "files_on_disk": usage["files"], "bytes_on_disk": usage["bytes"]}


def errors(filters: dict | None = None) -> dict:
    uid = (filters or {}).get("user_id")  # set => a normal user: only their own records
    recorded = repo.error_counts(filters)
    local = error_log.counts_by_category() if uid is None else {}  # the local log is system-wide
    health = storage_health(uid)
    recorded_missing = repo.ids_with_category("missing_audio", uid)
    missing_total = len(recorded_missing | set(health["missing_test_ids"]))
    categories = {c: int(recorded.get(c, 0)) for c in ERROR_CATEGORIES}
    categories["database_error"] += int(local.get("database_error", 0))
    categories["missing_audio"] = missing_total
    return {
        "categories": categories, "labels": ERROR_LABELS,
        "recorded_in_database": recorded, "local_log_events": local,
        "storage": {k: health[k] for k in ("records_with_audio", "files_on_disk", "bytes_on_disk")}
                   | {"missing_files": len(health["missing_test_ids"]), "orphan_files": len(health["orphan_keys"])},
        "missing_test_ids": health["missing_test_ids"], "orphan_keys": health["orphan_keys"],
        "ground_truth": repo.ground_truth_summary(filters),
        "incorrect_predictions": repo.incorrect_rows(filters),
        "problem_runs": repo.problem_rows(filters),
        "note": ("Correct / incorrect is counted only for runs that have a verified ground-truth label. "
                 "Runs without one are reported as 'unlabelled' - never as correct or incorrect."),
    }


def model_evaluation() -> dict:
    """Formal evaluation results (separate from live predictions)."""
    from backend.evaluation import STAGES

    latest = repo.list_evaluations(latest_only=True)
    out: dict = {"stages": {}, "available": bool(latest)}
    for st, meta in STAGES.items():
        by_split = {r["eval_split"]: r for r in latest if r["stage"] == st}
        out["stages"][st] = {"title": meta["title"], "class_labels": meta["class_labels"],
                             "positive_label": meta["positive_label"],
                             "test": by_split.get("test"), "validation": by_split.get("validation")}
    return out

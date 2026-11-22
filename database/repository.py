"""All SQL lives here. Every query is parameterised (no string-built values)."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Iterable

import pandas as pd
from sqlalchemy import text

from config.settings import get_settings
from database.connection import TABLES, get_engine, transaction

# ----------------------------------------------------------------- helpers
def _json_default(obj: Any):
    if hasattr(obj, "item"):  # numpy scalar
        return obj.item()
    if hasattr(obj, "tolist"):
        return obj.tolist()
    return str(obj)


def dumps(obj: Any) -> str:
    return json.dumps(obj, default=_json_default, ensure_ascii=False)


def _rows(result) -> list[dict]:
    return [dict(r) for r in result.mappings().all()]


_JOINED = """
SELECT r.*, a.original_filename, a.stored_filename, a.stored_path, a.file_extension,
       a.size_bytes, a.sha256, a.duration_seconds, a.sample_rate, a.channels,
       a.source, a.uploaded_at
FROM analysis_results r
JOIN audio_files a ON a.id = r.audio_file_id
"""

def _owner(user_id: int | None, alias: str = "") -> tuple[str, dict]:
    """(' AND <alias>user_id = :owner', params) when the query must be limited to one user."""
    if user_id is None:
        return "", {}
    return f" AND {alias}user_id = :owner", {"owner": int(user_id)}


# ------------------------------------------------------------------ writes
def save_analysis(audio: dict, result: dict, history: dict | None = None, user_id: int | None = None) -> int:
    """Insert audio metadata + analysis result (+ the prediction_history row, if given) in ONE
    transaction. `user_id` = the account that owns the analysis (None = no owner / API).
    Returns result id."""
    with transaction() as conn:
        audio_id = conn.execute(
            text("""
                INSERT INTO audio_files (original_filename, stored_filename, stored_path,
                    file_extension, size_bytes, sha256, duration_seconds, sample_rate,
                    channels, source)
                VALUES (:original_filename, :stored_filename, :stored_path, :file_extension,
                    :size_bytes, :sha256, :duration_seconds, :sample_rate, :channels, :source)
                RETURNING id
            """),
            audio,
        ).scalar_one()
        params = {**result, "audio_file_id": audio_id, "user_id": user_id,
                  "warnings": dumps(result.get("warnings", [])),
                  "details": dumps(result.get("details", {}))}
        if history is not None:
            from database import analytics_repository

            analytics_repository.insert_history(conn, {**history, "user_id": user_id})
        return conn.execute(
            text("""
                INSERT INTO analysis_results (analysis_id, audio_file_id, language, status,
                    stage1_status, stage1_label, stage1_class, stage1_prob_human,
                    stage1_prob_ai, stage1_model_version, stage1_error,
                    stage2_status, stage2_label, stage2_class, stage2_prob_phishing,
                    stage2_prob_legitimate, stage2_model_version, stage2_error,
                    transcript_provided, transcript_text, transcript_chars,
                    warnings, details, processing_ms, demo_mode, user_id)
                VALUES (:analysis_id, :audio_file_id, :language, :status,
                    :stage1_status, :stage1_label, :stage1_class, :stage1_prob_human,
                    :stage1_prob_ai, :stage1_model_version, :stage1_error,
                    :stage2_status, :stage2_label, :stage2_class, :stage2_prob_phishing,
                    :stage2_prob_legitimate, :stage2_model_version, :stage2_error,
                    :transcript_provided, :transcript_text, :transcript_chars,
                    CAST(:warnings AS jsonb), CAST(:details AS jsonb),
                    :processing_ms, :demo_mode, :user_id)
                RETURNING id
            """),
            params,
        ).scalar_one()


def delete_analysis(analysis_id: str, user_id: int | None = None) -> str | None:
    """Delete one analysis (and its audio row). Returns stored file path if any.
    With `user_id` only that user's own analysis can be deleted."""
    own, own_p = _owner(user_id)
    with transaction() as conn:
        row = conn.execute(
            text(f"""DELETE FROM audio_files WHERE id =
                    (SELECT audio_file_id FROM analysis_results WHERE analysis_id = :aid{own})
                    RETURNING stored_path"""),
            {"aid": analysis_id, **own_p},
        ).first()
    return row[0] if row else None


# ------------------------------------------------------------------- reads
def get_analysis(analysis_id: str, user_id: int | None = None) -> dict | None:
    """One analysis. With `user_id` it is returned only if that user owns it."""
    own, own_p = _owner(user_id, "r.")
    with get_engine().connect() as conn:
        rows = _rows(conn.execute(text(_JOINED + " WHERE r.analysis_id = :aid" + own),
                                  {"aid": analysis_id, **own_p}))
    return rows[0] if rows else None


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _where(filters: dict) -> tuple[str, dict]:
    clauses, params = [], {}
    if filters.get("user_id") is not None:  # per-user scope (set for normal users, absent for admins)
        params["owner"] = int(filters["user_id"])
        clauses.append("r.user_id = :owner")
    if filters.get("search"):
        params["q"] = f"%{_escape_like(filters['search'].strip())}%"
        clauses.append("(r.analysis_id ILIKE :q ESCAPE '\\' OR a.original_filename ILIKE :q "
                       "ESCAPE '\\' OR r.transcript_text ILIKE :q ESCAPE '\\')")
    if filters.get("date_from"):
        params["date_from"] = filters["date_from"]
        clauses.append("r.created_at >= :date_from")
    if filters.get("date_to"):
        params["date_to"] = filters["date_to"]
        clauses.append("r.created_at < :date_to")
    if filters.get("languages"):
        params["languages"] = list(filters["languages"])
        clauses.append("r.language = ANY(:languages)")
    if filters.get("stage1"):
        params["stage1"] = list(filters["stage1"])
        clauses.append("r.stage1_label = ANY(:stage1)")
    if filters.get("stage2"):
        picks = list(filters["stage2"])
        labels = [p for p in picks if p != "not_run"]
        parts = []
        if labels:
            params["stage2"] = labels
            parts.append("r.stage2_label = ANY(:stage2)")
        if "not_run" in picks:
            parts.append("r.stage2_status <> 'completed'")
        clauses.append("(" + " OR ".join(parts) + ")")
    if filters.get("statuses"):
        params["statuses"] = list(filters["statuses"])
        clauses.append("r.status = ANY(:statuses)")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def list_analyses(filters: dict | None = None, limit: int = 25, offset: int = 0) -> list[dict]:
    where, params = _where(filters or {})
    with get_engine().connect() as conn:
        return _rows(conn.execute(
            text(_JOINED + where + " ORDER BY r.created_at DESC, r.id DESC "
                 "LIMIT :limit OFFSET :offset"),
            {**params, "limit": int(limit), "offset": int(offset)},
        ))


def count_analyses(filters: dict | None = None) -> int:
    where, params = _where(filters or {})
    with get_engine().connect() as conn:
        return int(conn.execute(
            text("SELECT count(*) FROM analysis_results r JOIN audio_files a "
                 "ON a.id = r.audio_file_id" + where), params).scalar_one())


def recent_analyses(limit: int = 8, user_id: int | None = None) -> list[dict]:
    return list_analyses({"user_id": user_id}, limit=limit)


def distinct_languages(user_id: int | None = None) -> list[str]:
    own, own_p = _owner(user_id)
    with get_engine().connect() as conn:
        return [r[0] for r in conn.execute(
            text(f"SELECT DISTINCT language FROM analysis_results WHERE TRUE{own} ORDER BY 1"), own_p)]


def kpis(user_id: int | None = None) -> dict:
    own, own_p = _owner(user_id)
    with get_engine().connect() as conn:
        row = conn.execute(text(f"""
            SELECT count(*)                                              AS total,
                   count(*) FILTER (WHERE status = 'completed')          AS completed,
                   count(*) FILTER (WHERE status = 'partial')            AS partial,
                   count(*) FILTER (WHERE status = 'failed')             AS failed,
                   count(*) FILTER (WHERE stage1_status = 'completed')   AS stage1_done,
                   count(*) FILTER (WHERE stage1_label = 'AI-generated') AS ai_voice,
                   count(*) FILTER (WHERE stage2_status = 'completed')   AS stage2_done,
                   count(*) FILTER (WHERE stage2_label = 'phishing_like') AS phishing_like,
                   count(*) FILTER (WHERE stage2_status = 'skipped')     AS stage2_skipped,
                   avg(processing_ms)                                    AS avg_ms,
                   count(*) FILTER (WHERE created_at >= now() - interval '24 hours') AS last_24h
            FROM analysis_results WHERE TRUE{own}
        """), own_p).mappings().one()
    return {k: (float(v) if k == "avg_ms" and v is not None else (v or 0))
            for k, v in dict(row).items()}


def insights_frame(limit: int = 5000, user_id: int | None = None) -> pd.DataFrame:
    """Recent saved results (for Threat Insights charts)."""
    own, own_p = _owner(user_id, "r.")
    with get_engine().connect() as conn:
        rows = _rows(conn.execute(text(f"""
            SELECT r.analysis_id, r.created_at, r.language, r.status,
                   r.stage1_label, r.stage1_prob_ai, r.stage1_prob_human,
                   r.stage2_status, r.stage2_label, r.stage2_prob_phishing,
                   r.processing_ms, r.demo_mode, a.duration_seconds
            FROM analysis_results r JOIN audio_files a ON a.id = r.audio_file_id
            WHERE TRUE{own}
            ORDER BY r.created_at DESC LIMIT :limit
        """), {"limit": int(limit), **own_p}))
    df = pd.DataFrame(rows)
    if not df.empty:
        df["created_at"] = pd.to_datetime(df["created_at"], utc=True)
    return df


def table_counts() -> dict[str, int]:
    with get_engine().connect() as conn:  # TABLES is a fixed whitelist
        return {t: int(conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one())
                for t in TABLES}


# -------------------------------------------------------------- app settings
def get_app_settings() -> dict[str, str]:
    with get_engine().connect() as conn:
        return {k: v for k, v in conn.execute(text("SELECT key, value FROM app_settings"))}


def set_app_settings(values: dict[str, Any]) -> None:
    with transaction() as conn:
        for key, value in values.items():
            conn.execute(
                text("""INSERT INTO app_settings (key, value) VALUES (:k, :v)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
                                                        updated_at = now()"""),
                {"k": key, "v": str(value)},
            )


# ----------------------------------------------------------------- retention
def stored_files_older_than(days: int) -> list[dict]:
    with get_engine().connect() as conn:
        return _rows(conn.execute(
            text("SELECT id, stored_path FROM audio_files WHERE stored_path IS NOT NULL "
                 "AND uploaded_at < now() - make_interval(days => CAST(:d AS integer))"),
            {"d": int(days)}))


def clear_stored_paths(ids: Iterable[int]) -> None:
    ids = list(ids)
    if not ids:
        return
    with transaction() as conn:
        conn.execute(text("UPDATE audio_files SET stored_path = NULL WHERE id = ANY(:ids)"),
                     {"ids": ids})


def purge_records_older_than(days: int) -> tuple[int, list[str]]:
    """Delete analyses older than `days`. Returns (count, stored file paths to unlink)."""
    with transaction() as conn:
        rows = conn.execute(
            text("""DELETE FROM audio_files WHERE id IN (
                        SELECT audio_file_id FROM analysis_results
                        WHERE created_at < now() - make_interval(days => CAST(:d AS integer)))
                    RETURNING stored_path"""),
            {"d": int(days)}).all()
    return len(rows), [r[0] for r in rows if r[0]]

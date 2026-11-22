"""SQL for the Analytics Dashboard (prediction_history + model_evaluations).

Every value reaches SQL as a bound parameter. The only text that is spliced into a statement
comes from fixed whitelists in this file (sort columns, date buckets).
"""
from __future__ import annotations

import json
from typing import Any, Iterable

from sqlalchemy import text

from backend.utils import local_tz
from database.connection import get_engine, transaction

HISTORY_COLUMNS = (
    "test_id", "timestamp", "interface", "source", "language", "audio_filename", "audio_storage_key",
    "audio_format", "audio_size", "duration_seconds", "audio_sha256", "consent_to_store",
    "audio_deleted_at", "transcript", "transcript_source", "voice_status", "voice_prediction",
    "voice_probability", "voice_prob_ai", "voice_model_version", "phishing_status",
    "phishing_prediction", "phishing_probability", "phishing_prob_phishing",
    "phishing_model_version", "processing_time", "execution_status", "error_categories",
    "error_message", "warnings", "demo_mode", "user_id")

_NOT_NULL_DEFAULTS = {"interface": "ui", "consent_to_store": False, "transcript_source": "none",
                      "demo_mode": False}

SORTABLE = {"timestamp": "timestamp", "processing_time": "processing_time",
            "voice_probability": "voice_probability", "phishing_probability": "phishing_probability",
            "duration_seconds": "duration_seconds"}


def _rows(result) -> list[dict]:
    return [dict(r) for r in result.mappings().all()]


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ----------------------------------------------------------------- filters
def _where(f: dict | None) -> tuple[str, dict]:
    f = f or {}
    clauses, params = [], {}
    if f.get("user_id") is not None:  # per-user scope (set for normal users, absent for admins)
        params["owner"] = int(f["user_id"])
        clauses.append("user_id = :owner")
    if f.get("search"):
        params["q"] = f"%{_esc(str(f['search']).strip())}%"
        clauses.append("(test_id ILIKE :q ESCAPE '\\' OR audio_filename ILIKE :q ESCAPE '\\' "
                       "OR transcript ILIKE :q ESCAPE '\\')")
    if f.get("date_from"):
        params["date_from"] = f["date_from"]
        clauses.append("timestamp >= :date_from")
    if f.get("date_to"):
        params["date_to"] = f["date_to"]
        clauses.append("timestamp < :date_to")
    if f.get("voice"):
        params["voice"] = list(f["voice"])
        clauses.append("voice_prediction = ANY(:voice)")
    if f.get("phishing"):
        picks = list(f["phishing"])
        labels = [p for p in picks if p != "not_run"]
        parts = []
        if labels:
            params["phishing"] = labels
            parts.append("phishing_prediction = ANY(:phishing)")
        if "not_run" in picks:
            parts.append("(phishing_status IS NULL OR phishing_status <> 'completed')")
        clauses.append("(" + " OR ".join(parts) + ")")
    if f.get("statuses"):
        params["statuses"] = list(f["statuses"])
        clauses.append("execution_status = ANY(:statuses)")
    if f.get("error_category"):
        params["error_category"] = f["error_category"]
        clauses.append(":error_category = ANY(error_categories)")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _owner(user_id: int | None) -> tuple[str, dict]:
    """(' AND user_id = :owner', params) when a single-record query must be limited to one user."""
    if user_id is None:
        return "", {}
    return " AND user_id = :owner", {"owner": int(user_id)}


def _and(where: str, extra: str) -> str:
    return f"{where} AND {extra}" if where else f" WHERE {extra}"


# ------------------------------------------------------------------ writes
def insert_history(conn, row: dict) -> None:
    """Insert one prediction_history row using an existing connection/transaction."""
    data = {c: row.get(c) for c in HISTORY_COLUMNS}
    for col, default in _NOT_NULL_DEFAULTS.items():  # an explicit NULL would override the column default
        if data[col] is None:
            data[col] = default
    data["warnings"] = json.dumps(row.get("warnings") or [], ensure_ascii=False)
    data["error_categories"] = list(row.get("error_categories") or [])
    cols = ", ".join(HISTORY_COLUMNS)
    vals = ", ".join("CAST(:warnings AS jsonb)" if c == "warnings" else f":{c}" for c in HISTORY_COLUMNS)
    conn.execute(text(f"INSERT INTO prediction_history ({cols}) VALUES ({vals})"), data)


def save_history(row: dict) -> None:
    with transaction() as conn:
        insert_history(conn, row)


def delete_test(test_id: str, user_id: int | None = None) -> dict:
    """Delete the history row AND the matching legacy rows in one transaction (only the owner's
    when `user_id` is given). Returns {"found": bool, "storage_key": str|None, "legacy_path": str|None}."""
    own, own_p = _owner(user_id)
    with transaction() as conn:
        h = conn.execute(text(f"DELETE FROM prediction_history WHERE test_id = :t{own} RETURNING audio_storage_key"),
                         {"t": test_id, **own_p}).first()
        legacy = conn.execute(
            text(f"""DELETE FROM audio_files WHERE id =
                    (SELECT audio_file_id FROM analysis_results WHERE analysis_id = :t{own})
                    RETURNING stored_path"""), {"t": test_id, **own_p}).first()
    return {"found": bool(h or legacy), "storage_key": h[0] if h else None,
            "legacy_path": legacy[0] if legacy else None}


def clear_audio(test_id: str, user_id: int | None = None) -> bool:
    """Forget the stored audio of one test (record is kept). True if the test exists (and is the user's)."""
    own, own_p = _owner(user_id)
    with transaction() as conn:
        n = conn.execute(
            text(f"""UPDATE prediction_history SET audio_storage_key = NULL, audio_deleted_at = now()
                    WHERE test_id = :t{own}"""), {"t": test_id, **own_p}).rowcount
        conn.execute(
            text(f"""UPDATE audio_files SET stored_path = NULL WHERE id =
                    (SELECT audio_file_id FROM analysis_results WHERE analysis_id = :t{own})"""),
            {"t": test_id, **own_p})
    return n > 0


def set_ground_truth(test_id: str, voice: str | None, phishing: str | None, note: str | None,
                     user_id: int | None = None) -> bool:
    own, own_p = _owner(user_id)
    with transaction() as conn:
        n = conn.execute(
            text(f"""UPDATE prediction_history SET true_voice_label = CAST(:v AS varchar), true_phishing_label = CAST(:p AS varchar),
                    ground_truth_note = :n,
                    ground_truth_set_at = CASE WHEN CAST(:v AS varchar) IS NULL AND CAST(:p AS varchar) IS NULL THEN NULL ELSE now() END
                    WHERE test_id = :t{own}"""),
            {"t": test_id, "v": voice, "p": phishing, "n": (note or None), **own_p}).rowcount
    return n > 0


# ------------------------------------------------------------------- reads
def get_history(test_id: str, user_id: int | None = None) -> dict | None:
    """One history row. With `user_id` it is returned only if that user owns it."""
    own, own_p = _owner(user_id)
    with get_engine().connect() as conn:
        rows = _rows(conn.execute(text(f"SELECT * FROM prediction_history WHERE test_id = :t{own}"),
                                  {"t": test_id, **own_p}))
    return rows[0] if rows else None


def list_history(filters: dict | None = None, limit: int = 25, offset: int = 0,
                 sort: str = "timestamp", descending: bool = True) -> list[dict]:
    where, params = _where(filters)
    col = SORTABLE.get(sort, "timestamp")
    order = f"{col} {'DESC' if descending else 'ASC'} NULLS LAST, test_id DESC"
    with get_engine().connect() as conn:
        return _rows(conn.execute(
            text(f"SELECT * FROM prediction_history{where} ORDER BY {order} LIMIT :limit OFFSET :offset"),
            {**params, "limit": int(limit), "offset": int(offset)}))


def count_history(filters: dict | None = None) -> int:
    where, params = _where(filters)
    with get_engine().connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM prediction_history{where}"), params).scalar_one())


def overview(filters: dict | None = None) -> dict:
    where, params = _where(filters)
    with get_engine().connect() as conn:
        row = conn.execute(text(f"""
            SELECT count(*)                                                      AS total,
                   count(*) FILTER (WHERE execution_status = 'success')          AS success,
                   count(*) FILTER (WHERE execution_status = 'partial')          AS partial,
                   count(*) FILTER (WHERE execution_status = 'failed')           AS failed,
                   count(*) FILTER (WHERE voice_prediction = 'human')            AS human_voice,
                   count(*) FILTER (WHERE voice_prediction = 'AI-generated')     AS ai_voice,
                   count(*) FILTER (WHERE phishing_prediction = 'legitimate_like') AS legitimate,
                   count(*) FILTER (WHERE phishing_prediction = 'phishing_like') AS phishing,
                   count(*) FILTER (WHERE phishing_status IS NULL OR phishing_status <> 'completed') AS transcript_not_run,
                   avg(processing_time)                                          AS avg_processing_time,
                   percentile_cont(0.5)  WITHIN GROUP (ORDER BY processing_time) AS median_processing_time,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY processing_time) AS p95_processing_time,
                   min(processing_time)                                          AS min_processing_time,
                   max(processing_time)                                          AS max_processing_time,
                   count(*) FILTER (WHERE audio_storage_key IS NOT NULL)         AS audio_retained,
                   coalesce(sum(audio_size) FILTER (WHERE audio_storage_key IS NOT NULL), 0) AS audio_bytes,
                   min(timestamp)                                                AS first_test,
                   max(timestamp)                                                AS last_test
            FROM prediction_history{where}"""), params).mappings().one()
    out = dict(row)
    for k in ("avg_processing_time", "median_processing_time", "p95_processing_time",
              "min_processing_time", "max_processing_time"):
        out[k] = None if out[k] is None else float(out[k])
    return out


def activity(filters: dict | None = None, bucket: str = "day") -> list[dict]:
    """Test runs per local-time day or week, split by execution status."""
    unit = {"day": "day", "week": "week"}[bucket]  # whitelist -> safe to splice
    where, params = _where(filters)
    with get_engine().connect() as conn:
        return _rows(conn.execute(text(f"""
            SELECT date_trunc('{unit}', timestamp AT TIME ZONE :tz)::date AS period,
                   count(*) AS total,
                   count(*) FILTER (WHERE execution_status = 'success') AS success,
                   count(*) FILTER (WHERE execution_status = 'partial') AS partial,
                   count(*) FILTER (WHERE execution_status = 'failed')  AS failed,
                   avg(processing_time) AS avg_processing_time
            FROM prediction_history{where} GROUP BY 1 ORDER BY 1"""),
            {**params, "tz": str(local_tz())}))


def processing_times(filters: dict | None = None, limit: int = 20000) -> list[float]:
    where, params = _where(filters)
    with get_engine().connect() as conn:
        res = conn.execute(text(
            f"SELECT processing_time FROM prediction_history{_and(where, 'processing_time IS NOT NULL')} "
            "ORDER BY timestamp DESC LIMIT :limit"), {**params, "limit": int(limit)})
        return [float(r[0]) for r in res]


def error_counts(filters: dict | None = None) -> dict[str, int]:
    where, params = _where(filters)
    with get_engine().connect() as conn:
        res = conn.execute(text(
            f"SELECT c, count(*) FROM prediction_history, unnest(error_categories) AS c{where} GROUP BY c"),
            params)
        return {r[0]: int(r[1]) for r in res}


def problem_rows(filters: dict | None = None, limit: int = 200) -> list[dict]:
    where, params = _where(filters)
    cond = "(execution_status <> 'success' OR cardinality(error_categories) > 0)"
    with get_engine().connect() as conn:
        return _rows(conn.execute(text(f"""
            SELECT test_id, timestamp, audio_filename, execution_status, error_categories, error_message,
                   interface FROM prediction_history{_and(where, cond)}
            ORDER BY timestamp DESC LIMIT :limit"""), {**params, "limit": int(limit)}))


def audio_keys(limit: int = 50000, user_id: int | None = None) -> list[dict]:
    own, own_p = _owner(user_id)
    with get_engine().connect() as conn:
        return _rows(conn.execute(text(
            "SELECT test_id, audio_storage_key, audio_size FROM prediction_history "
            f"WHERE audio_storage_key IS NOT NULL{own} ORDER BY timestamp DESC LIMIT :limit"),
            {"limit": limit, **own_p}))


def ids_with_category(category: str, user_id: int | None = None) -> set[str]:
    own, own_p = _owner(user_id)
    with get_engine().connect() as conn:
        return {r[0] for r in conn.execute(
            text(f"SELECT test_id FROM prediction_history WHERE :c = ANY(error_categories){own}"),
            {"c": category, **own_p})}


def all_storage_keys() -> set[str]:
    with get_engine().connect() as conn:
        return {r[0] for r in conn.execute(text(
            "SELECT audio_storage_key FROM prediction_history WHERE audio_storage_key IS NOT NULL"))}


def ground_truth_summary(filters: dict | None = None) -> dict:
    """Correct/incorrect counts ONLY for rows that carry a verified ground-truth label."""
    where, params = _where(filters)
    with get_engine().connect() as conn:
        r = conn.execute(text(f"""
            SELECT
              count(*) FILTER (WHERE voice_prediction IS NOT NULL)                       AS voice_predicted,
              count(*) FILTER (WHERE voice_prediction IS NOT NULL AND true_voice_label IS NOT NULL) AS voice_labelled,
              count(*) FILTER (WHERE voice_prediction IS NOT NULL AND true_voice_label = voice_prediction) AS voice_correct,
              count(*) FILTER (WHERE phishing_prediction IS NOT NULL)                    AS phishing_predicted,
              count(*) FILTER (WHERE phishing_prediction IS NOT NULL AND true_phishing_label IS NOT NULL) AS phishing_labelled,
              count(*) FILTER (WHERE phishing_prediction IS NOT NULL AND true_phishing_label = phishing_prediction) AS phishing_correct
            FROM prediction_history{where}"""), params).mappings().one()
    out = {k: int(v) for k, v in dict(r).items()}
    out["voice_incorrect"] = out["voice_labelled"] - out["voice_correct"]
    out["phishing_incorrect"] = out["phishing_labelled"] - out["phishing_correct"]
    out["voice_unlabelled"] = out["voice_predicted"] - out["voice_labelled"]
    out["phishing_unlabelled"] = out["phishing_predicted"] - out["phishing_labelled"]
    return out


def incorrect_rows(filters: dict | None = None, limit: int = 200) -> list[dict]:
    where, params = _where(filters)
    cond = ("((voice_prediction IS NOT NULL AND true_voice_label IS NOT NULL AND voice_prediction <> true_voice_label) "
            "OR (phishing_prediction IS NOT NULL AND true_phishing_label IS NOT NULL "
            "AND phishing_prediction <> true_phishing_label))")
    with get_engine().connect() as conn:
        return _rows(conn.execute(text(f"""
            SELECT test_id, timestamp, audio_filename, voice_prediction, true_voice_label,
                   phishing_prediction, true_phishing_label, ground_truth_note
            FROM prediction_history{_and(where, cond)} ORDER BY timestamp DESC LIMIT :limit"""),
            {**params, "limit": int(limit)}))


def export_rows(filters: dict | None = None, limit: int = 100000) -> list[dict]:
    return list_history(filters, limit=limit, offset=0)


# ------------------------------------------------------- model evaluations
EVAL_COLUMNS = ("stage", "model_name", "model_version", "dataset_name", "dataset_version", "eval_split",
                "evaluated_on", "n_train", "n_validation", "n_test", "n_eval_samples", "positive_label",
                "class_labels", "accuracy", "balanced_accuracy", "precision_score", "recall_score",
                "f1_score", "confusion_matrix", "metrics_origin", "source_note")


def upsert_evaluation(row: dict) -> int:
    data = {c: row.get(c) for c in EVAL_COLUMNS}
    data["class_labels"] = json.dumps(row["class_labels"])
    data["confusion_matrix"] = None if row.get("confusion_matrix") is None else json.dumps(row["confusion_matrix"])
    cols = ", ".join(EVAL_COLUMNS)
    vals = ", ".join(f"CAST(:{c} AS jsonb)" if c in ("class_labels", "confusion_matrix") else f":{c}"
                     for c in EVAL_COLUMNS)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in EVAL_COLUMNS
                        if c not in ("stage", "model_version", "dataset_name", "dataset_version", "eval_split"))
    with transaction() as conn:
        return conn.execute(text(f"""
            INSERT INTO model_evaluations ({cols}) VALUES ({vals})
            ON CONFLICT (stage, model_version, dataset_name, dataset_version, eval_split)
            DO UPDATE SET {updates}, created_at = now() RETURNING id"""), data).scalar_one()


def list_evaluations(stage: int | None = None, latest_only: bool = False) -> list[dict]:
    params: dict[str, Any] = {}
    where = ""
    if stage is not None:
        where = " WHERE stage = :stage"
        params["stage"] = int(stage)
    base = f"SELECT * FROM model_evaluations{where}"
    if latest_only:  # newest row for each (stage, split)
        sql = (f"SELECT DISTINCT ON (stage, eval_split) * FROM ({base}) m "
               "ORDER BY stage, eval_split, evaluated_on DESC, id DESC")
    else:
        sql = base + " ORDER BY stage, eval_split, evaluated_on DESC, id DESC"
    with get_engine().connect() as conn:
        rows = _rows(conn.execute(text(sql), params))
    for r in rows:
        for k in ("accuracy", "balanced_accuracy", "precision_score", "recall_score", "f1_score"):
            r[k] = None if r[k] is None else float(r[k])
    return rows


def delete_evaluation(eval_id: int) -> bool:
    with transaction() as conn:
        return conn.execute(text("DELETE FROM model_evaluations WHERE id = :i"), {"i": int(eval_id)}).rowcount > 0


# --------------------------------------------------------------- retention
def audio_older_than(days: int) -> list[dict]:
    with get_engine().connect() as conn:
        return _rows(conn.execute(text(
            "SELECT test_id, audio_storage_key FROM prediction_history WHERE audio_storage_key IS NOT NULL "
            "AND timestamp < now() - make_interval(days => CAST(:d AS integer))"), {"d": int(days)}))


def clear_audio_for(test_ids: Iterable[str]) -> None:
    ids = list(test_ids)
    if not ids:
        return
    with transaction() as conn:
        conn.execute(text("UPDATE prediction_history SET audio_storage_key = NULL, audio_deleted_at = now() "
                          "WHERE test_id = ANY(:ids)"), {"ids": ids})
        conn.execute(text("""UPDATE audio_files SET stored_path = NULL WHERE id IN
                             (SELECT audio_file_id FROM analysis_results WHERE analysis_id = ANY(:ids))"""),
                     {"ids": ids})


def purge_older_than(days: int) -> tuple[int, list[str]]:
    """Delete whole test records older than `days` (history + legacy). Returns (count, storage keys)."""
    with transaction() as conn:
        rows = conn.execute(text(
            "DELETE FROM prediction_history WHERE timestamp < now() - make_interval(days => CAST(:d AS integer)) "
            "RETURNING test_id, audio_storage_key"), {"d": int(days)}).all()
        ids = [r[0] for r in rows]
        if ids:
            conn.execute(text("""DELETE FROM audio_files WHERE id IN
                                 (SELECT audio_file_id FROM analysis_results WHERE analysis_id = ANY(:ids))"""),
                         {"ids": ids})
    return len(rows), [r[1] for r in rows if r[1]]

"""Run against a THROWAWAY PostgreSQL database: set TEST_DATABASE_URL (see conftest)."""
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("sqlalchemy")
from sqlalchemy import text  # noqa: E402


def audio(name="a.wav", **kw):
    row = {"original_filename": name, "stored_filename": f"u_{name}", "stored_path": None,
           "file_extension": "wav", "size_bytes": 10, "sha256": "a" * 64, "duration_seconds": 1.0,
           "sample_rate": 16000, "channels": 1, "source": "upload"}
    row.update(kw)
    return row


def result(aid, **kw):
    row = {"analysis_id": aid, "language": "Hindi", "status": "completed",
           "stage1_status": "completed", "stage1_label": "AI-generated", "stage1_class": 1,
           "stage1_prob_human": 0.2, "stage1_prob_ai": 0.8, "stage1_model_version": "v", "stage1_error": None,
           "stage2_status": "completed", "stage2_label": "phishing_like", "stage2_class": 1,
           "stage2_prob_phishing": 0.9, "stage2_prob_legitimate": 0.1, "stage2_model_version": "v2",
           "stage2_error": None, "transcript_provided": True, "transcript_text": "नमस्ते 100% OTP_test",
           "transcript_chars": 18, "warnings": ["w"], "details": {"k": [1, 2]}, "processing_ms": 50,
           "demo_mode": False}
    row.update(kw)
    return row


def test_init_is_idempotent_and_non_destructive(pg):
    from database import repository
    from database.init_db import init_schema

    repository.save_analysis(audio(), result("VG-1"))
    init_schema()
    init_schema()
    assert repository.table_counts()["analysis_results"] == 1


def test_save_and_roundtrip_jsonb_and_unicode(pg):
    from database import repository

    repository.save_analysis(audio(), result("VG-2"))
    row = repository.get_analysis("VG-2")
    assert row["warnings"] == ["w"] and row["details"] == {"k": [1, 2]}
    assert row["transcript_text"].startswith("नमस्ते") and row["original_filename"] == "a.wav"


def test_save_is_atomic_on_failure(pg):
    from database import repository

    repository.save_analysis(audio("a.wav"), result("VG-3"))
    with pytest.raises(Exception):  # duplicate analysis_id -> whole transaction rolls back
        repository.save_analysis(audio("b.wav"), result("VG-3"))
    counts = repository.table_counts()
    assert (counts["audio_files"], counts["analysis_results"], counts["app_settings"]) == (1, 1, 0)


def test_filters_search_and_pagination(pg):
    from database import repository

    repository.save_analysis(audio("one.wav"), result("VG-A"))
    repository.save_analysis(audio("two.wav"), result("VG-B", language="English", stage1_label="human",
                                                      stage1_prob_ai=0.1, stage1_prob_human=0.9,
                                                      stage2_status="skipped", stage2_label=None,
                                                      stage2_prob_phishing=None, stage2_prob_legitimate=None,
                                                      stage2_class=None, transcript_text=None,
                                                      transcript_provided=False, transcript_chars=0))
    lst = repository.list_analyses
    assert [r["analysis_id"] for r in lst({"languages": ["English"]})] == ["VG-B"]
    assert [r["analysis_id"] for r in lst({"stage1": ["AI-generated"]})] == ["VG-A"]
    assert [r["analysis_id"] for r in lst({"stage2": ["not_run"]})] == ["VG-B"]
    assert [r["analysis_id"] for r in lst({"stage2": ["phishing_like"]})] == ["VG-A"]
    assert [r["analysis_id"] for r in lst({"search": "two.wav"})] == ["VG-B"]
    assert [r["analysis_id"] for r in lst({"search": "100%"})] == ["VG-A"]       # % is literal
    assert lst({"search": "100_"}) == []                                          # _ is literal
    assert repository.count_analyses({}) == 2
    assert len(lst({}, limit=1, offset=1)) == 1
    now = datetime.now(timezone.utc)
    assert repository.count_analyses({"date_from": now - timedelta(hours=1), "date_to": now + timedelta(hours=1)}) == 2
    assert repository.count_analyses({"date_from": now + timedelta(hours=1)}) == 0


def test_kpis_and_insights(pg):
    from database import repository

    assert repository.kpis()["total"] == 0
    repository.save_analysis(audio(), result("VG-K"))
    k = repository.kpis()
    assert k["total"] == 1 and k["ai_voice"] == 1 and k["phishing_like"] == 1 and k["avg_ms"] == 50.0
    assert len(repository.insights_frame()) == 1


def test_delete_and_retention(pg):
    from database import repository

    repository.save_analysis(audio(stored_path="/tmp/x.wav"), result("VG-D"))
    assert repository.delete_analysis("VG-D") == "/tmp/x.wav"
    assert repository.table_counts()["audio_files"] == 0  # cascade removed both rows
    repository.save_analysis(audio("o.wav", stored_path="/tmp/o.wav"), result("VG-OLD"))
    with repository.get_engine().begin() as c:
        c.execute(text("UPDATE analysis_results SET created_at = now() - interval '40 days'"))
        c.execute(text("UPDATE audio_files SET uploaded_at = now() - interval '40 days'"))
    assert len(repository.stored_files_older_than(30)) == 1
    n, paths = repository.purge_records_older_than(30)
    assert n == 1 and paths == ["/tmp/o.wav"] and repository.count_analyses({}) == 0


def test_settings_upsert_and_runtime_load(pg):
    from backend import runtime_settings
    from database import repository

    repository.set_app_settings({"max_upload_mb": 7, "keep_audio_files": True})
    repository.set_app_settings({"max_upload_mb": 9})
    rt, err = runtime_settings.load()
    assert err is None and rt.max_upload_mb == 9 and rt.keep_audio_files is True


def test_check_constraints_reject_bad_values(pg):
    from database import repository

    with pytest.raises(Exception):
        repository.save_analysis(audio(), result("VG-BAD", stage1_prob_ai=1.5))

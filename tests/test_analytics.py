"""Analytics Dashboard: audio storage, evaluation import, pipeline->history, repository, API."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend import analytics_reports, analytics_service, audio_store, error_log, evaluation, history_service, pipeline
from backend.runtime_settings import RuntimeSettings
from backend.validation import ValidationError
from database import analytics_repository as repo
from tests.test_pipeline import FakeRegistry

RT = RuntimeSettings(keep_audio_files=True)


def analyse(wav, reg=None, consent=True, transcript="hello", **kw):
    return pipeline.analyze_audio("call.wav", wav, "Hindi", transcript, rt=kw.pop("rt", RT),
                                  registry=reg or FakeRegistry(), store_audio=consent, **kw)


# ------------------------------------------------------------ audio store
def test_resolve_rejects_traversal_and_bad_keys(isolated_dirs):
    for bad in ("../x.wav", "/etc/passwd", "2026/11/../../a.wav", "2026\\11\\a.wav", "", "2026/11/a.exe",
                "2026/11/..%2f.wav", "x/2026/11/VG-1.wav"):
        with pytest.raises(audio_store.AudioAccessError):
            audio_store.resolve(bad)


def test_symlink_escape_blocked(isolated_dirs, tmp_path):
    root = audio_store.root()
    (tmp_path / "outside").mkdir()
    (root / "2026").symlink_to(tmp_path / "outside", target_is_directory=True)
    with pytest.raises(audio_store.AudioAccessError):
        audio_store.resolve("2026/11/VG-ABC123.wav")


def test_store_is_byte_identical_and_secure_delete(isolated_dirs, tmp_path, wav_bytes):
    src = tmp_path / "in.wav"
    src.write_bytes(wav_bytes)
    import hashlib
    key, path = audio_store.store_file(src, "VG-TEST-0001", "wav", hashlib.sha256(wav_bytes).hexdigest())
    assert path.read_bytes() == wav_bytes and audio_store.exists(key)
    assert audio_store.verify_integrity(key, hashlib.sha256(wav_bytes).hexdigest())["ok"]
    path.write_bytes(wav_bytes + b"tamper")
    assert not audio_store.verify_integrity(key, hashlib.sha256(wav_bytes).hexdigest())["ok"]
    assert audio_store.secure_delete(key) and not path.exists()
    assert audio_store.secure_delete(key) is False


# -------------------------------------------------------------- evaluation
CM = [[40, 10], [5, 45]]


def _payload(**over):
    p = {"stage": 1, "model_name": "SVM", "model_version": "v1", "dataset_name": "ds", "dataset_version": "1",
         "evaluated_on": "2026-01-01", "splits": {"test": {"confusion_matrix": CM}}}
    p.update(over)
    return p


def test_metrics_derived_from_confusion_matrix():
    m = evaluation.metrics_from_confusion(CM)
    assert m["accuracy"] == pytest.approx(0.85) and m["precision"] == pytest.approx(45 / 55)
    assert m["recall"] == pytest.approx(0.9) and m["balanced_accuracy"] == pytest.approx((0.9 + 0.8) / 2)
    assert evaluation.metrics_from_confusion([[5, 0], [0, 0]])["precision"] is None  # undefined, not 0


def test_import_rejects_inconsistent_missing_and_template():
    rows = evaluation.parse_import(_payload())
    assert rows[0]["n_eval_samples"] == 100 and rows[0]["metrics_origin"] == "derived_from_confusion_matrix"
    with pytest.raises(evaluation.EvaluationError, match="does not match"):
        evaluation.parse_import(_payload(splits={"test": {"confusion_matrix": CM, "accuracy": 0.99}}))
    with pytest.raises(evaluation.EvaluationError):
        evaluation.parse_import(_payload(dataset_name=None))
    with pytest.raises(evaluation.EvaluationError):
        evaluation.parse_import(evaluation.TEMPLATE)
    with pytest.raises(evaluation.EvaluationError, match="Unknown split"):
        evaluation.parse_import(_payload(splits={"train": {"confusion_matrix": CM}}))
    with pytest.raises(evaluation.EvaluationError, match="n_test"):
        evaluation.parse_import(_payload(n_test=99))


def test_evaluations_stored_separately_validation_vs_test(pg):
    for r in evaluation.parse_import(_payload(stage=2, splits={"test": {"confusion_matrix": CM},
                                                              "validation": {"confusion_matrix": [[9, 1], [2, 8]]}})):
        repo.upsert_evaluation(r)
    ev = analytics_service.model_evaluation()["stages"][2]
    assert ev["test"]["n_eval_samples"] == 100 and ev["validation"]["n_eval_samples"] == 20
    assert ev["test"]["accuracy"] == pytest.approx(0.85) and ev["validation"]["accuracy"] == pytest.approx(0.85)
    assert analytics_service.model_evaluation()["stages"][1]["test"] is None  # nothing invented
    repo.upsert_evaluation(evaluation.parse_import(_payload(stage=2, splits={"test": {"confusion_matrix": CM}}))[0])
    assert len(repo.list_evaluations(stage=2)) == 2  # upsert, no duplicate


# ----------------------------------------------- pipeline -> prediction_history
def test_success_with_consent_stores_audio_and_history(pg, wav_bytes):
    out = analyse(wav_bytes)
    tid = out["test_id"]
    h = repo.get_history(tid)
    assert out["saved"] and h["execution_status"] == "success" and h["consent_to_store"]
    assert h["voice_prediction"] == "human" and h["voice_probability"] == pytest.approx(0.8)
    assert h["phishing_prediction"] == "legitimate_like" and h["phishing_probability"] == pytest.approx(0.9)
    assert h["transcript"] == "hello" and h["transcript_source"] == "manual" and h["processing_time"] > 0
    assert h["audio_format"] == "wav" and h["audio_size"] == len(wav_bytes) and h["duration_seconds"] > 1
    data, ctype, name = history_service.load_audio(tid)
    assert data == wav_bytes and ctype == "audio/wav" and name == f"{tid}.wav"  # original, unmodified


def test_no_consent_means_no_audio_but_record(pg, wav_bytes):
    out = analyse(wav_bytes, consent=False)
    h = repo.get_history(out["test_id"])
    assert h["audio_storage_key"] is None and not h["consent_to_store"]
    assert history_service.audio_state(h) == "not_retained"
    assert audio_store.list_keys() == []


def test_invalid_upload_is_recorded_as_failed(pg):
    with pytest.raises(ValidationError):
        pipeline.analyze_audio("evil.exe", b"MZ", "Hindi", None, rt=RT, registry=FakeRegistry(), store_audio=True)
    rows = repo.list_history({"statuses": ["failed"]})
    assert len(rows) == 1 and rows[0]["error_categories"] == ["invalid_audio"] and rows[0]["audio_filename"] == "evil.exe"


def test_stage_failure_is_partial_with_model_failure(pg, wav_bytes):
    out = analyse(wav_bytes, reg=FakeRegistry(s2="fail"))
    h = repo.get_history(out["test_id"])
    assert h["execution_status"] == "partial" and "model_failure" in h["error_categories"]


def test_db_failure_leaves_no_orphan_audio_and_is_logged(pg, wav_bytes, monkeypatch):
    from database import repository
    monkeypatch.setattr(repository, "save_analysis", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    out = analyse(wav_bytes)
    assert out["saved"] is False and audio_store.list_keys() == []
    assert error_log.counts_by_category().get("database_error") == 1


def test_unified_delete_removes_everything(pg, wav_bytes):
    from database import repository
    tid = analyse(wav_bytes)["test_id"]
    assert audio_store.list_keys()
    res = history_service.delete_test(tid)
    assert res["audio_deleted"] and repo.get_history(tid) is None
    assert repository.get_analysis(tid) is None and audio_store.list_keys() == []
    with pytest.raises(history_service.HistoryNotFound):
        history_service.delete_test(tid)


def test_delete_audio_only_keeps_record(pg, wav_bytes):
    tid = analyse(wav_bytes)["test_id"]
    history_service.delete_audio(tid)
    h = repo.get_history(tid)
    assert h and history_service.audio_state(h) == "deleted" and audio_store.list_keys() == []


# ------------------------------------------------------ repository / service
def test_kpis_filters_and_ground_truth(pg, wav_bytes):
    a = analyse(wav_bytes)["test_id"]
    analyse(wav_bytes, transcript=None)
    analyse(wav_bytes, reg=FakeRegistry(s1="fail"))
    with pytest.raises(ValidationError):
        pipeline.analyze_audio("x.txt", b"x", "Hindi", None, rt=RT, registry=FakeRegistry())
    o = analytics_service.overview()
    assert (o["total"], o["success"], o["partial"], o["failed"]) == (4, 2, 1, 1)
    assert o["human_voice"] == 2 and o["legitimate"] == 2 and o["transcript_not_run"] == 2
    assert repo.count_history({"search": "call.wav"}) == 3
    assert repo.count_history({"phishing": ["not_run"]}) == 2
    assert repo.count_history({"voice": ["AI-generated"]}) == 0
    assert repo.count_history({"statuses": ["failed", "partial"]}) == 2
    assert repo.count_history({"search": "100%"}) == 0  # wildcard characters are escaped
    gt = repo.ground_truth_summary()
    assert gt["voice_labelled"] == 0 and gt["voice_unlabelled"] == 2  # unknown truth is never scored
    history_service.set_ground_truth(a, "AI-generated", "legitimate_like", "recorded by me")
    gt = repo.ground_truth_summary()
    assert (gt["voice_labelled"], gt["voice_correct"], gt["voice_incorrect"]) == (1, 0, 1)
    assert (gt["phishing_correct"], gt["phishing_incorrect"]) == (1, 0)
    assert [r["test_id"] for r in repo.incorrect_rows()] == [a]
    pred = analytics_service.predictions()
    assert sum(d["total"] for d in pred["activity_daily"]) == 4


def test_errors_detect_missing_and_orphan_files(pg, wav_bytes):
    tid = analyse(wav_bytes)["test_id"]
    path, *_ = history_service.locate_audio(tid)
    path.unlink()
    (audio_store.root() / "2026").mkdir(exist_ok=True)
    (audio_store.root() / "2026" / "01").mkdir(exist_ok=True)
    (audio_store.root() / "2026" / "01" / "VG-ORPHAN1.wav").write_bytes(b"x")
    e = analytics_service.errors()
    assert e["categories"]["missing_audio"] == 1 and e["storage"]["orphan_files"] == 1
    with pytest.raises(audio_store.AudioMissingError):
        history_service.locate_audio(tid)


def test_reports_are_safe_and_valid(pg, wav_bytes):
    tid = analyse(wav_bytes, transcript="=cmd|' /C calc'!A0")["test_id"]
    csv_bytes = analytics_reports.history_csv(repo.export_rows())
    assert b"'=cmd" in csv_bytes and tid.encode() in csv_bytes  # formula injection neutralised
    today = date.today()
    flt = {}
    ov, daily, err = analytics_service.overview(flt), repo.activity(flt, "day"), analytics_service.errors(flt)
    assert analytics_reports.period_pdf(today, today, ov, daily, err)[:4] == b"%PDF"
    assert b"Total test runs" in analytics_reports.period_csv(today, today, ov, daily, err)
    assert analytics_reports.evaluation_pdf(analytics_service.model_evaluation())[:4] == b"%PDF"


def test_retention_removes_old_audio(pg, wav_bytes):
    from sqlalchemy import text
    from backend import maintenance
    from database.connection import transaction
    tid = analyse(wav_bytes)["test_id"]
    with transaction() as c:
        c.execute(text("UPDATE prediction_history SET timestamp = now() - interval '10 days' WHERE test_id=:t"), {"t": tid})
    res = maintenance.run_retention(RuntimeSettings(audio_retention_days=5, record_retention_days=0))
    h = repo.get_history(tid)
    assert res["audio_files_removed"] == 1 and h and history_service.audio_state(h) == "deleted"
    maintenance.run_retention(RuntimeSettings(audio_retention_days=0, record_retention_days=5))
    assert repo.get_history(tid) is None


def test_backfill_of_legacy_rows(pg, wav_bytes):
    from database import repository
    from database.init_db import init_schema
    out = analyse(wav_bytes, consent=False)
    from database.connection import transaction
    from sqlalchemy import text
    with transaction() as c:
        c.execute(text("DELETE FROM prediction_history"))
    init_schema()
    h = repo.get_history(out["test_id"])
    assert h and h["voice_prediction"] == "human" and h["execution_status"] == "success"
    init_schema()  # idempotent
    assert repo.count_history() == 1 and repository.get_analysis(out["test_id"])


# --------------------------------------------------------------------- API
@pytest.fixture
def client(pg, monkeypatch):
    monkeypatch.setenv("API_KEY", "reader-key")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-key")
    from api.main import app
    return TestClient(app, raise_server_exceptions=False)


R, A = {"X-API-Key": "reader-key"}, {"X-API-Key": "admin-key"}


def test_api_auth_fail_closed(pg, monkeypatch):
    from api.main import app
    c = TestClient(app)
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    assert c.get("/analytics/overview").status_code == 503
    monkeypatch.setenv("API_KEY", "k")
    assert c.get("/analytics/overview").status_code == 401
    assert c.get("/analytics/overview", headers={"X-API-Key": "wrong"}).status_code == 401
    assert c.get("/analytics/overview", headers={"X-API-Key": "k"}).status_code == 200


def test_api_history_audio_export_delete_flow(client, wav_bytes):
    tid = analyse(wav_bytes)["test_id"]
    r = client.get("/analytics/history", headers=R, params={"page_size": 5, "voice": "human"})
    body = r.json()
    assert r.status_code == 200 and body["total"] == 1 and "audio_storage_key" not in body["items"][0]
    assert body["items"][0]["audio_url"] == f"/analytics/history/{tid}/audio"
    assert client.get(f"/analytics/history/{tid}", headers=R).json()["transcript"] == "hello"
    a = client.get(f"/analytics/history/{tid}/audio", headers=R)
    assert a.status_code == 200 and a.content == wav_bytes and a.headers["content-type"] == "audio/wav"
    assert a.headers["cache-control"] == "private, no-store" and a.headers["content-disposition"].startswith("inline")
    assert client.get(f"/analytics/history/{tid}/audio", headers=R, params={"download": True}).status_code == 403
    d = client.get(f"/analytics/history/{tid}/audio", headers=A, params={"download": True})
    assert d.status_code == 200 and d.headers["content-disposition"].startswith("attachment")
    exp = client.get("/analytics/export", headers=R)
    assert exp.headers["content-type"].startswith("text/csv") and tid in exp.text
    assert client.delete(f"/analytics/history/{tid}", headers=R).status_code == 403
    assert client.delete(f"/analytics/history/{tid}", headers=A).json()["audio_deleted"] is True
    assert client.get(f"/analytics/history/{tid}", headers=R).status_code == 404
    assert client.get(f"/analytics/history/{tid}/audio", headers=R).status_code == 404
    assert audio_store.list_keys() == []


def test_api_validation_and_errors(client, wav_bytes):
    assert client.get("/analytics/history", headers=R, params={"page_size": 1000}).status_code == 422
    assert client.get("/analytics/history", headers=R, params={"voice": "robot"}).status_code == 422
    assert client.get("/analytics/history", headers=R, params={"date_from": "2026-02-02", "date_to": "2026-01-01"}).status_code == 422
    assert client.get("/analytics/history/..%2f..%2fetc", headers=R).status_code in (404, 422)
    assert client.get("/analytics/history/bad id!", headers=R).status_code == 422
    assert client.get("/analytics/history/VG-NOPE-0001", headers=R).status_code == 404
    assert client.get("/analytics/model-evaluation", headers=R).json()["available"] is False
    bad = client.post("/analytics/model-evaluation", headers=A, json={"stage": 1})
    assert bad.status_code == 422 and client.post("/analytics/model-evaluation", headers=R, json=_payload()).status_code == 403
    ok = client.post("/analytics/model-evaluation", headers=A, json=_payload())
    assert ok.status_code == 201 and client.get("/analytics/model-evaluation", headers=R).json()["available"]
    assert client.get("/analytics/errors", headers=R).status_code == 200
    assert client.get("/analytics/report", headers=R, params={"kind": "evaluation", "fmt": "pdf"}).content[:4] == b"%PDF"
    tid = analyse(wav_bytes)["test_id"]
    gt = client.put(f"/analytics/history/{tid}/ground-truth", headers=A, json={"true_voice_label": "human"})
    assert gt.status_code == 200 and gt.json()["true_voice_label"] == "human"
    assert client.put(f"/analytics/history/{tid}/ground-truth", headers=A, json={"true_voice_label": "cat"}).status_code == 422


def test_api_analyze_stores_with_consent_and_records_invalid(client, wav_bytes, monkeypatch):
    monkeypatch.setattr(pipeline, "get_registry", lambda: FakeRegistry())
    monkeypatch.setenv("API_KEY", "reader-key")
    files = {"file": ("call.wav", wav_bytes, "audio/wav")}
    r = client.post("/analyze", files=files, data={"transcript": "namaste", "consent_to_store": "true",
                                                    "auto_transcribe": "false"}, headers=R)
    assert r.status_code == 200, r.text
    assert r.json()["audio_stored"] is True
    bad = client.post("/analyze", files={"file": ("a.exe", b"MZ", "application/octet-stream")}, headers=R)
    assert bad.status_code in (400, 415, 422)
    assert client.get("/analytics/overview", headers=R).json()["failed"] == 1
    assert client.get("/analytics/errors", headers=R).json()["categories"]["invalid_audio"] == 1


def test_asr_failure_marks_run_partial(pg, wav_bytes):
    class BrokenAsr:
        def status(self):
            return {"enabled": True, "package_installed": True, "model_size": "x", "device": "cpu", "compute_type": "x"}

        def transcribe(self, *a, **k):
            raise RuntimeError("asr boom")
    out = analyse(wav_bytes, transcript=None, auto_transcribe=True, asr=BrokenAsr())
    h = repo.get_history(out["test_id"])
    assert h["execution_status"] == "partial" and h["error_categories"] == ["asr_failure"]
    assert h["transcript_source"] == "none" and h["phishing_status"] == "skipped"

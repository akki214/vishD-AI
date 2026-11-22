"""Batch collection, execution (fake registry, no DB/librosa needed), analytics and exports."""
import io
import zipfile

import pytest

from backend import batch, batch_analytics as ba, batch_reports
from backend.runtime_settings import RuntimeSettings
from tests.conftest import write_wav

PHISH = "Your account will be blocked today. Please share your OTP and card number immediately."
LEGIT = "Hello, I am calling to confirm your appointment tomorrow at ten. Will that work for you?"


class FakeRegistry:
    """Deterministic stand-in for the models: AI probability derived from the file name."""

    def ensure_loaded(self):
        pass

    def audio_front_end(self):
        return 16000, 10.0

    def run_stage1(self, path):
        ai = 0.9 if "ai" in path.lower() else 0.1
        return {"label": "AI-generated" if ai > .5 else "human", "class": int(ai > .5), "prob_human": 1 - ai,
                "prob_ai": ai, "model_version": "fake", "limitations": [], "features": [0.0] * 40}

    def run_stage2(self, text):
        p = 0.9 if "otp" in text.lower() else 0.1
        return {"label": "phishing_like" if p > .5 else "legitimate_like", "class": int(p > .5),
                "prob_phishing": p, "prob_legitimate": 1 - p, "model_version": "fake2", "warning": "w"}


def _wav(tmp_path, name, freq=220.0):
    return write_wav(tmp_path / name, freq=freq).read_bytes()


def _uploads(tmp_path, n=6):
    ups = []
    for i in range(n):
        ups.append((f"call_{i}{'_ai' if i % 3 == 0 else ''}.wav", _wav(tmp_path, f"w{i}.wav", 200 + 17 * i)))
    return ups


def test_collect_audio_txt_csv_and_zip(tmp_path):
    ups = _uploads(tmp_path, 3)
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("folder/zipped_a.wav", _wav(tmp_path, "z.wav", 333))
        z.writestr("__MACOSX/._zipped_a.wav", b"junk")
        z.writestr("notes.docx", b"nope")
    csv_bytes = f"filename,transcript\n{ups[0][0]},{PHISH}\n".encode()
    res = batch.collect_inputs(ups + [("pack.zip", zbuf.getvalue()), ("transcripts.csv", csv_bytes),
                                      ("call_1.txt", LEGIT.encode())])
    names = [i.filename for i in res.items]
    assert "zipped_a.wav" in names and len(names) == 4
    tx = {i.filename: i.transcript for i in res.items}
    assert tx[ups[0][0]] == PHISH and tx["call_1.wav"] == LEGIT
    assert res.transcripts_matched == 2


def test_duplicates_and_limits(tmp_path):
    w = _wav(tmp_path, "d.wav")
    res = batch.collect_inputs([("a.wav", w), ("b.wav", w), ("c.wav", _wav(tmp_path, "c.wav", 300))], max_files=1)
    assert len(res.items) == 1 and len(res.duplicates) == 1 and any("limit" in p for p in res.problems)


def test_same_name_different_content_kept(tmp_path):
    res = batch.collect_inputs([("x.wav", _wav(tmp_path, "1.wav", 200)), ("x.wav", _wav(tmp_path, "2.wav", 400))])
    assert sorted(i.filename for i in res.items) == ["x (2).wav", "x.wav"]


def test_bad_zip_reported():
    res = batch.collect_inputs([("broken.zip", b"not a zip")])
    assert res.items == [] and any("not a valid ZIP" in p for p in res.problems)


def test_run_batch_isolates_bad_files_and_scores(isolated_dirs, tmp_path):
    ups = _uploads(tmp_path, 6)
    items = batch.collect_inputs(ups).items
    items[0].transcript, items[1].transcript = PHISH, LEGIT
    items.append(batch.BatchItem("fake.wav", b"RIFFxxxxWAVEgarbage"))     # corrupt
    items.append(batch.BatchItem("bad.mp4", b"1234"))                      # wrong type
    seen = []
    rows = batch.run_batch(items, "Hindi", rt=RuntimeSettings(keep_audio_files=False), registry=FakeRegistry(),
                           persist=False, progress=lambda d, t, r: seen.append((d, t)))
    assert [r["file"] for r in rows] == [i.filename for i in items]       # original order
    assert seen[-1] == (8, 8)
    by = {r["file"]: r for r in rows}
    assert by["call_0_ai.wav"]["risk_level"] in ("High", "Critical") and by["call_0_ai.wav"]["voice_label"] == "AI-generated"
    assert by["call_1.wav"]["risk_level"] == "Low"
    assert by["call_2.wav"]["risk_level"] == "Not assessed"               # no transcript -> not assessed
    assert by["fake.wav"]["status"] == "invalid" and by["bad.mp4"]["status"] == "invalid"
    assert by["call_0_ai.wav"]["tactic_keys"] and by["call_0_ai.wav"]["highlights"]


def test_parallel_workers_same_result(isolated_dirs, tmp_path):
    items = batch.collect_inputs(_uploads(tmp_path, 8)).items
    for it in items:
        it.transcript = PHISH
    rt = RuntimeSettings(keep_audio_files=False)
    a = batch.run_batch(items, rt=rt, registry=FakeRegistry(), persist=False, workers=1)
    b = batch.run_batch(items, rt=rt, registry=FakeRegistry(), persist=False, workers=4)
    assert [(r["file"], r["risk_score"]) for r in a] == [(r["file"], r["risk_score"]) for r in b]


def test_transcript_privacy_when_storage_off(isolated_dirs, tmp_path):
    items = batch.collect_inputs(_uploads(tmp_path, 1)).items
    items[0].transcript = PHISH
    rt = RuntimeSettings(keep_audio_files=False, store_transcripts=False)
    row = batch.run_batch(items, rt=rt, registry=FakeRegistry(), persist=False)[0]
    assert row["transcript"] is None and row["highlights"] == []
    assert row["tactics"] and all("matches" not in t and "snippets" not in t for t in row["tactics"])


@pytest.fixture
def finished(isolated_dirs, tmp_path):
    items = batch.collect_inputs(_uploads(tmp_path, 12)).items
    for i, it in enumerate(items):
        it.transcript = PHISH if i % 2 == 0 else LEGIT
    items.append(batch.BatchItem("zzz.wav", b"bogus"))
    return batch.run_batch(items, rt=RuntimeSettings(keep_audio_files=False), registry=FakeRegistry(), persist=False)


def test_analytics_summary_and_insights(finished):
    df = ba.to_frame(finished)
    s = ba.summary(df, wall_seconds=10)
    assert s["total"] == 13 and s["invalid"] == 1 and s["analysed"] == 12
    assert s["high_critical"] == 6 and s["assessed"] == 12
    assert s["ai_voice"] == 4 and s["files_per_minute"] == pytest.approx(78.0)
    tc = ba.tactic_counts(df)
    assert tc.iloc[0]["calls"] == 6
    lines = ba.insights(df, s)
    assert any("High or Critical" in x for x in lines)
    files, tactics, z = ba.tactic_matrix(df)
    assert len(z) == len(files) and all(len(r) == len(tactics) for r in z)
    assert ba.triage(df).iloc[0]["risk_score"] == df["risk_score"].max()
    assert ba.histogram_bins(df)["calls"].sum() == 12


def test_exports(finished):
    df = ba.to_frame(finished)
    s = ba.summary(df, 5)
    ins = ba.insights(df, s)
    csv_b = batch_reports.rows_csv(finished)
    assert csv_b.startswith("﻿".encode()) and b"risk_level" in csv_b and len(csv_b.splitlines()) == 14
    assert b'"calls"' in batch_reports.batch_json(finished, s, ins)
    pdf = batch_reports.batch_pdf(finished, s, ins, df)
    assert pdf[:4] == b"%PDF" and len(pdf) > 5000

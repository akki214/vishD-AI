import pytest

from backend import pipeline
from backend.runtime_settings import RuntimeSettings
from backend.validation import ValidationError


class FakeRegistry:
    """Test double so pipeline mechanics can be tested without librosa/DB."""

    def __init__(self, s1="ok", s2="ok"):
        self.s1, self.s2 = s1, s2
        self.paths = []

    def audio_front_end(self):
        return 16000, 10.0

    def run_stage1(self, path):
        self.paths.append(path)
        if self.s1 == "fail":
            raise RuntimeError("stage1 boom")
        return {"label": "human", "class": 0, "prob_human": 0.8, "prob_ai": 0.2,
                "model_version": "fake", "limitations": [], "features": [0.0] * 40}

    def run_stage2(self, text):
        if self.s2 == "fail":
            raise RuntimeError("stage2 boom")
        return {"label": "legitimate_like", "class": 0, "prob_phishing": 0.1, "prob_legitimate": 0.9,
                "model_version": "fake2", "warning": "w"}


RT = RuntimeSettings()


def run(wav, reg, transcript=None, lang="Hindi", keep=False, **kw):
    rt = RuntimeSettings(keep_audio_files=keep)
    return pipeline.analyze_audio("c.wav", wav, lang, transcript, rt=rt, registry=reg, persist=False, **kw)


def test_no_transcript_skips_stage2(isolated_dirs, wav_bytes):
    out = run(wav_bytes, FakeRegistry())
    assert out["stage2_status"] == "skipped" and out["stage2_label"] is None
    assert out["status"] == "completed" and out["transcript_provided"] is False
    assert any("Not run — transcript unavailable." in w for w in out["warnings"])


def test_transcript_runs_stage2(isolated_dirs, wav_bytes):
    out = run(wav_bytes, FakeRegistry(), transcript="  hello  ")
    assert out["stage2_status"] == "completed" and out["transcript_text"] == "hello"


def test_stage1_failure_is_recorded_not_faked(isolated_dirs, wav_bytes):
    out = run(wav_bytes, FakeRegistry(s1="fail"), transcript="x")
    assert out["stage1_status"] == "failed" and out["stage1_label"] is None
    assert out["stage1_prob_ai"] is None and "boom" in out["stage1_error"]
    assert out["status"] == "partial"


def test_both_fail_is_failed(isolated_dirs, wav_bytes):
    assert run(wav_bytes, FakeRegistry("fail", "fail"), "x")["status"] == "failed"
    assert run(wav_bytes, FakeRegistry("fail"))["status"] == "failed"  # stage2 skipped


def test_staging_file_is_always_removed(isolated_dirs, wav_bytes):
    """uploads/ is only a staging area; permanent storage is audio_storage/ (see test_analytics_*)."""
    up = isolated_dirs / "uploads"
    out = run(wav_bytes, FakeRegistry())
    assert list(up.iterdir()) == [] and out["stored_path"] is None
    out = run(wav_bytes, FakeRegistry(), keep=True)  # persist=False -> nothing is stored permanently
    assert list(up.iterdir()) == [] and out["stored_path"] is None


def test_non_hindi_language_warns(isolated_dirs, wav_bytes):
    out = run(wav_bytes, FakeRegistry(), lang="English")
    assert any("out-of-distribution" in w for w in out["warnings"])


def test_invalid_audio_raises_and_leaves_nothing(isolated_dirs):
    with pytest.raises(ValidationError):
        run(b"not audio", FakeRegistry())
    assert list((isolated_dirs / "uploads").iterdir()) == []


def test_analysis_id_format():
    import re

    assert re.fullmatch(r"VG-\d{8}-[0-9A-F]{6}", pipeline.new_analysis_id())

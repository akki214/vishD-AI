import pytest

from backend import pipeline
from backend.asr import ASRUnavailable
from backend.runtime_settings import RuntimeSettings
from tests.test_pipeline import FakeRegistry


class FakeASR:
    def __init__(self, text="नमस्ते यह परीक्षण है", fail=False):
        self.text, self.fail, self.calls = text, fail, 0

    def transcribe(self, path, language="Hindi"):
        self.calls += 1
        if self.fail:
            raise ASRUnavailable("asr boom")
        return {"transcript": self.text, "language": "hi", "language_probability": 0.99,
                "model_size": "small", "asr_version": "t", "processing_seconds": 0.1}


def run(wav, transcript=None, **kw):
    return pipeline.analyze_audio("c.wav", wav, "Hindi", transcript, rt=RuntimeSettings(),
                                  registry=FakeRegistry(), persist=False, **kw)


def test_asr_fills_empty_transcript(isolated_dirs, wav_bytes):
    asr = FakeASR()
    out = run(wav_bytes, auto_transcribe=True, asr=asr)
    assert asr.calls == 1 and out["stage2_status"] == "completed"
    assert out["transcript_text"] == asr.text and out["details"]["transcript_source"] == "asr"
    assert any("Faster-Whisper" in w for w in out["warnings"])


def test_user_transcript_wins_and_asr_not_called(isolated_dirs, wav_bytes):
    asr = FakeASR()
    out = run(wav_bytes, transcript="hello", auto_transcribe=True, asr=asr)
    assert asr.calls == 0 and out["details"]["transcript_source"] == "user"


def test_auto_transcribe_off_keeps_old_behaviour(isolated_dirs, wav_bytes):
    asr = FakeASR()
    out = run(wav_bytes, auto_transcribe=False, asr=asr)
    assert asr.calls == 0 and out["stage2_status"] == "skipped"


def test_asr_failure_is_recorded_not_faked(isolated_dirs, wav_bytes):
    out = run(wav_bytes, auto_transcribe=True, asr=FakeASR(fail=True))
    assert out["stage2_status"] == "skipped" and out["transcript_text"] is None
    assert out["details"]["asr"]["error"].endswith("asr boom")
    assert any("Speech-to-text failed" in w for w in out["warnings"])
    assert out["stage1_status"] == "completed"


def test_empty_asr_result_skips_stage2(isolated_dirs, wav_bytes):
    out = run(wav_bytes, auto_transcribe=True, asr=FakeASR(text="  "))
    assert out["stage2_status"] == "skipped"
    assert any("no transcript" in w for w in out["warnings"])


def test_engine_disabled(monkeypatch):
    from backend import asr
    from config import settings

    monkeypatch.setenv("ASR_ENABLED", "false")
    settings.get_settings.cache_clear()
    with pytest.raises(ASRUnavailable):
        asr.ASREngine().transcribe("x.wav")
    settings.get_settings.cache_clear()

import pytest

from backend.inference import ModelRegistry, ModelUnavailable


def test_stage2_real_model_returns_valid_probabilities():
    reg = ModelRegistry()
    reg.ensure_loaded()
    assert reg.stage2.loaded, reg.stage2.error
    out = reg.run_stage2("आपका बैंक खाता बंद हो जाएगा, अभी अपना OTP बताइए")
    assert out["label"] in {"phishing_like", "legitimate_like"}
    assert out["class"] in (0, 1)
    assert abs(out["prob_phishing"] + out["prob_legitimate"] - 1) < 1e-6
    assert out["model_version"] == "stage2_text_baseline_v3"


def test_stage2_rejects_blank_transcript():
    reg = ModelRegistry()
    with pytest.raises(ValueError):
        reg.run_stage2("   ")


def test_missing_artifacts_report_real_error_and_never_predict(tmp_path):
    reg = ModelRegistry(models_dir=tmp_path)  # empty folder
    status = {s["key"]: s for s in reg.status()}
    for key in ("stage1", "stage2"):
        assert status[key]["loaded"] is False
        assert "not found" in status[key]["error"].lower()
    with pytest.raises(ModelUnavailable):
        reg.run_stage1("whatever.wav")
    with pytest.raises(ModelUnavailable):
        reg.run_stage2("text")


def test_stage1_uses_40_mfcc_features_and_valid_probabilities(tmp_path):
    pytest.importorskip("librosa")
    from tests.conftest import write_wav

    reg = ModelRegistry()
    reg.ensure_loaded()
    assert reg.stage1.loaded, reg.stage1.error
    out = reg.run_stage1(str(write_wav(tmp_path / "a.wav", seconds=2)))
    assert len(out["features"]) == 40
    assert out["label"] in {"human", "AI-generated"}
    assert abs(out["prob_human"] + out["prob_ai"] - 1) < 1e-6


def test_supplied_artifacts_are_present():
    from config.settings import get_settings

    d = get_settings().models_dir
    for f in ("vishguard_authenticity.py", "vishguard_authenticity_svm.joblib", "vishguard_stage2.py",
              "vishguard_stage2_text_baseline_v3.joblib", "vishguard_integrated.py"):
        assert (d / f).is_file(), f

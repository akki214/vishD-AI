import pytest

from backend.validation import Limits, ValidationError, safe_filename, validate_and_store

LIM = Limits(max_upload_mb=1, max_seconds=5, min_seconds=0.5)


def test_safe_filename_strips_paths_and_unsafe_chars():
    assert safe_filename("../../etc/pass wd?.wav") == "pass_wd"
    assert safe_filename("कॉल.wav") == "audio"
    assert safe_filename("") == "audio"
    assert len(safe_filename("a" * 500 + ".wav")) <= 80


def test_valid_wav_is_stored_with_metadata(tmp_path, wav_bytes):
    meta = validate_and_store("My Call.wav", wav_bytes, LIM, tmp_path)
    assert meta.path.is_file() and meta.path.parent == tmp_path
    assert meta.stored_filename.endswith("_My_Call.wav")
    assert abs(meta.duration_seconds - 1.5) < 0.01
    assert meta.sample_rate == 16000 and len(meta.sha256) == 64


def test_rejects_unsupported_extension(tmp_path, wav_bytes):
    with pytest.raises(ValidationError, match="Unsupported"):
        validate_and_store("x.exe", wav_bytes, LIM, tmp_path / "up")
    assert not (tmp_path / "up").exists() or list((tmp_path / "up").iterdir()) == []


def test_rejects_empty_and_oversize(tmp_path):
    with pytest.raises(ValidationError, match="empty"):
        validate_and_store("a.wav", b"", LIM, tmp_path)
    with pytest.raises(ValidationError, match="limit"):
        validate_and_store("a.wav", b"RIFF" + b"0" * (2 * 1024 * 1024), LIM, tmp_path)


def test_rejects_extension_content_mismatch(tmp_path):
    with pytest.raises(ValidationError, match="does not look like"):
        validate_and_store("fake.wav", b"MZ\x90\x00" + b"0" * 100, LIM, tmp_path)


def test_rejects_corrupt_audio_and_cleans_up(tmp_path):
    with pytest.raises(ValidationError, match="could not be decoded"):
        validate_and_store("bad.wav", b"RIFF1234WAVE" + b"\x00" * 64, LIM, tmp_path / "up")
    assert list((tmp_path / "up").iterdir()) == []


def test_duration_limits(tmp_path):
    from tests.conftest import write_wav

    short = write_wav(tmp_path / "s.wav", seconds=0.2).read_bytes()
    long_ = write_wav(tmp_path / "l.wav", seconds=6).read_bytes()
    out = tmp_path / "up"
    with pytest.raises(ValidationError, match="too short"):
        validate_and_store("s.wav", short, LIM, out)
    with pytest.raises(ValidationError, match="limit"):
        validate_and_store("l.wav", long_, LIM, out)
    assert list(out.iterdir()) == []

import csv
import io
import json
from datetime import datetime, timezone

from backend import reports


def sample_row(**over):
    row = {
        "analysis_id": "VG-20260101-ABC123", "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "language": "Hindi", "status": "completed", "original_filename": "call.wav",
        "file_extension": "wav", "size_bytes": 1000, "duration_seconds": 2.0, "sample_rate": 16000,
        "channels": 1, "sha256": "0" * 64, "source": "upload", "stored_path": None,
        "stage1_status": "completed", "stage1_label": "human", "stage1_class": 0,
        "stage1_prob_human": 0.7, "stage1_prob_ai": 0.3, "stage1_model_version": "t1", "stage1_error": None,
        "stage2_status": "skipped", "stage2_label": None, "stage2_class": None,
        "stage2_prob_phishing": None, "stage2_prob_legitimate": None, "stage2_model_version": None,
        "stage2_error": None, "transcript_provided": False, "transcript_text": None, "transcript_chars": 0,
        "warnings": ["w1", "w2"], "details": {"interpretation": "x", "preprocessing": {"envelope": [0.1], "rms": 0.1}},
        "processing_ms": 12, "demo_mode": False,
    }
    row.update(over)
    return row


def test_json_report_structure_and_skip_note():
    d = json.loads(reports.result_json(sample_row()))
    assert d["voice_authenticity"]["predicted_label"] == "human"
    assert d["transcript_phishing_risk"]["note"] == "Not run — transcript unavailable."
    assert "envelope" not in d["preprocessing"]


def test_csv_has_header_and_hindi_roundtrip():
    raw = reports.rows_csv([sample_row(transcript_text="नमस्ते", transcript_provided=True)])
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows[0] == reports.CSV_COLUMNS
    assert rows[1][rows[0].index("transcript_text")] == "नमस्ते"
    assert rows[1][rows[0].index("warnings")] == "w1 | w2"


def test_pdf_is_generated_even_with_hindi_text():
    pdf = reports.result_pdf(sample_row(transcript_text="नमस्ते", transcript_provided=True,
                                        stage2_status="completed", stage2_label="phishing_like",
                                        stage2_prob_phishing=0.9, stage2_prob_legitimate=0.1))
    assert pdf.startswith(b"%PDF") and len(pdf) > 1500

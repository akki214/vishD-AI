"""Report generation: JSON, CSV and PDF exports built from saved analysis rows."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from xml.sax.saxutils import escape

from backend.utils import fmt_bytes, fmt_dt, pct
from config.settings import APP_NAME, APP_VERSION

CSV_COLUMNS = [
    "analysis_id", "created_at", "original_filename", "duration_seconds", "language", "status",
    "stage1_status", "stage1_label", "stage1_prob_human", "stage1_prob_ai", "stage1_model_version",
    "stage2_status", "stage2_label", "stage2_prob_phishing", "stage2_prob_legitimate",
    "stage2_model_version", "transcript_provided", "transcript_chars", "transcript_text",
    "processing_ms", "demo_mode", "warnings",
]

DISCLAIMER = ("Experimental prototype. Both models were trained on controlled datasets with "
              "source confounds; probabilities are model estimates, not calibrated confidence. "
              "Neither result verifies caller identity or proves fraud.")


def _iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def result_dict(row: dict) -> dict:
    """Structured, export-friendly view of one analysis (no waveform bulk data)."""
    details = dict(row.get("details") or {})
    pre = dict(details.get("preprocessing") or {})
    pre.pop("envelope", None)
    return {
        "report": {"generator": f"{APP_NAME} {APP_VERSION}", "analysis_id": row["analysis_id"],
                   "created_at": _iso(row.get("created_at")), "status": row["status"],
                   "demo_mode": bool(row.get("demo_mode"))},
        "audio": {k: row.get(k) for k in ("original_filename", "file_extension", "size_bytes",
                                          "duration_seconds", "sample_rate", "channels",
                                          "sha256", "source")},
        "language": row["language"],
        "voice_authenticity": {
            "status": row["stage1_status"], "predicted_label": row.get("stage1_label"),
            "predicted_class": row.get("stage1_class"),
            "model_estimated_probabilities": {"human": row.get("stage1_prob_human"),
                                              "ai_generated": row.get("stage1_prob_ai")},
            "model_version": row.get("stage1_model_version"), "error": row.get("stage1_error")},
        "transcript_phishing_risk": {
            "status": row["stage2_status"], "predicted_label": row.get("stage2_label"),
            "predicted_class": row.get("stage2_class"),
            "model_estimated_probabilities": {"phishing_like": row.get("stage2_prob_phishing"),
                                              "legitimate_like": row.get("stage2_prob_legitimate")},
            "model_version": row.get("stage2_model_version"), "error": row.get("stage2_error"),
            "transcript_provided": row.get("transcript_provided"),
            "transcript_chars": row.get("transcript_chars"),
            "note": "Not run — transcript unavailable." if row["stage2_status"] == "skipped" else None},
        "warnings": row.get("warnings") or [],
        "preprocessing": pre, "mfcc_features_40": details.get("features"),
        "processing_ms": row.get("processing_ms"),
        "interpretation": details.get("interpretation"), "disclaimer": DISCLAIMER,
    }


def result_json(row: dict) -> bytes:
    return json.dumps(result_dict(row), indent=2, ensure_ascii=False, default=str).encode("utf-8")


def _csv_value(row: dict, col: str):
    v = row.get(col)
    if col == "warnings":
        return " | ".join(v or [])
    return _iso(v) if isinstance(v, datetime) else v


def rows_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for row in rows:
        w.writerow([_csv_value(row, c) for c in CSV_COLUMNS])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM so Excel shows Hindi correctly


def result_csv(row: dict) -> bytes:
    return rows_csv([row])


def _latin(text: str | None) -> str:
    """The built-in PDF fonts cannot render Devanagari; never print broken glyphs."""
    if not text:
        return "—"
    try:
        text.encode("latin-1")
        return text
    except UnicodeEncodeError:
        return "[non-Latin script omitted from PDF — see JSON/CSV export]"


def result_pdf(row: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=colors.HexColor("#0e7490"), fontSize=20)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=colors.HexColor("#0f172a"))
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9.5, leading=13)
    small = ParagraphStyle("s", parent=body, fontSize=8, textColor=colors.HexColor("#475569"))

    def table(data):
        t = Table([[Paragraph(escape(str(a)), body), Paragraph(escape(str(b)), body)] for a, b in data],
                  colWidths=[55 * mm, 115 * mm])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
                               ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#ecfeff")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t

    d = result_dict(row)
    s1, s2 = d["voice_authenticity"], d["transcript_phishing_risk"]
    story = [Paragraph(f"{APP_NAME} — Analysis Report", h1),
             Paragraph(f"Analysis ID <b>{escape(row['analysis_id'])}</b> · "
                       f"{escape(fmt_dt(row.get('created_at')))}", body), Spacer(1, 6)]
    if row.get("demo_mode"):
        story += [Paragraph("<b>DEMO MODE</b> — sample input was used (model outputs are real).", body)]
    story += [Paragraph("Audio", h2), table([
        ("File", _latin(row.get("original_filename"))), ("Size", fmt_bytes(row.get("size_bytes"))),
        ("Duration", f"{row.get('duration_seconds', 0):.2f} s"),
        ("Sample rate / channels", f"{row.get('sample_rate') or '—'} Hz / {row.get('channels') or '—'}"),
        ("Language (selected)", row["language"]), ("Overall status", row["status"]),
        ("SHA-256", row.get("sha256"))])]
    story += [Paragraph("Stage 1 — Voice authenticity", h2)]
    if s1["status"] == "completed":
        story.append(table([("Prediction", s1["predicted_label"]),
                            ("P(human) — model estimate", pct(row.get("stage1_prob_human"))),
                            ("P(AI-generated) — model estimate", pct(row.get("stage1_prob_ai"))),
                            ("Model version", s1["model_version"])]))
    else:
        story.append(table([("Status", "failed"), ("Error", _latin(s1["error"]))]))
    story += [Paragraph("Stage 2 — Transcript phishing risk", h2)]
    if s2["status"] == "completed":
        story.append(table([("Prediction", s2["predicted_label"]),
                            ("P(phishing-like) — model estimate", pct(row.get("stage2_prob_phishing"))),
                            ("P(legitimate-like) — model estimate", pct(row.get("stage2_prob_legitimate"))),
                            ("Model version", s2["model_version"]),
                            ("Transcript", _latin(row.get("transcript_text"))[:1200])]))
    elif s2["status"] == "skipped":
        story.append(table([("Status", "Not run — transcript unavailable.")]))
    else:
        story.append(table([("Status", "failed"), ("Error", _latin(s2["error"]))]))
    if d["warnings"]:
        story.append(Paragraph("Warnings", h2))
        story += [Paragraph("• " + escape(_latin(w)), body) for w in d["warnings"]]
    story += [Spacer(1, 10), Paragraph(escape(d["interpretation"] or ""), body),
              Spacer(1, 4), Paragraph(escape(DISCLAIMER), small)]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                      topMargin=16 * mm, bottomMargin=16 * mm,
                      title=f"{APP_NAME} {row['analysis_id']}").build(story)
    return buf.getvalue()

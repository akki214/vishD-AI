"""Exports for the Analytics Dashboard: history CSV, date-range reports, model-evaluation report.

* CSV cells that start with = + - @ are prefixed with an apostrophe (spreadsheet formula injection).
* Reports never contain audio; PDFs also leave out transcripts (built-in PDF fonts cannot show
  Devanagari, and transcripts are personal data - use the access-controlled CSV instead).
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timezone
from xml.sax.saxutils import escape

from backend.utils import fmt_bytes, fmt_dt
from config.settings import APP_NAME, APP_VERSION

HISTORY_COLUMNS = [
    "test_id", "timestamp", "audio_filename", "audio_format", "audio_size", "duration_seconds",
    "audio_stored", "language", "transcript", "transcript_source", "voice_prediction",
    "voice_probability", "voice_prob_ai", "phishing_prediction", "phishing_probability",
    "phishing_prob_phishing", "processing_time", "execution_status", "error_categories",
    "error_message", "true_voice_label", "true_phishing_label", "interface", "demo_mode"]

DISCLAIMER = ("Experimental prototype. Live prediction statistics describe what the models predicted; "
              "they are not accuracy figures. Accuracy-type metrics come only from the formal model "
              "evaluation results, which are reported separately.")


def _safe(v):
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).isoformat()
    if isinstance(v, (list, tuple)):
        v = "; ".join(map(str, v))
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def history_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HISTORY_COLUMNS)
    for r in rows:
        r = dict(r, audio_stored="yes" if r.get("audio_storage_key") else "no")
        w.writerow([_safe(r.get(c)) for c in HISTORY_COLUMNS])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM -> Excel shows Hindi correctly


def _pct(v):
    return "n/a" if v is None else f"{v * 100:.1f}%"


def period_rows(start: date, end: date, ov: dict, daily: list[dict], err: dict) -> list[list]:
    rows = [["VISHGUARD AI - analytics report"], ["Period", f"{start} to {end}"],
            ["Generated (UTC)", datetime.now(timezone.utc).isoformat(timespec="seconds")], [],
            ["Summary"], ["Total test runs", ov["total"]], ["Successful runs", ov["success"]],
            ["Partial runs", ov["partial"]], ["Failed runs", ov["failed"]],
            ["Human-like voice predictions", ov["human_voice"]],
            ["AI-generated-like voice predictions", ov["ai_voice"]],
            ["Legitimate-like transcript predictions", ov["legitimate"]],
            ["Phishing-like transcript predictions", ov["phishing"]],
            ["Transcript stage not run", ov["transcript_not_run"]],
            ["Average processing time (s)", None if ov["avg_processing_time"] is None
             else round(ov["avg_processing_time"], 3)], [],
            ["Errors by category (recorded)"]]
    rows += [[k, v] for k, v in err["recorded_in_database"].items()] or [["none", 0]]
    rows += [[], ["Daily breakdown"], ["date", "total", "success", "partial", "failed", "avg_processing_time_s"]]
    rows += [[str(d["period"]), d["total"], d["success"], d["partial"], d["failed"],
              None if d["avg_processing_time"] is None else round(float(d["avg_processing_time"]), 3)]
             for d in daily]
    return rows


def period_csv(start: date, end: date, ov: dict, daily: list[dict], err: dict) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(period_rows(start, end, ov, daily, err))
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _pdf_table(data, widths, header=True):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, Table, TableStyle

    body = ParagraphStyle("c", parent=getSampleStyleSheet()["BodyText"], fontSize=9, leading=12)
    t = Table([[Paragraph(escape(str(c)), body) for c in row] for row in data], colWidths=widths)
    style = [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    style.append(("BACKGROUND", (0, 0), (-1, 0) if header else (0, -1), colors.HexColor("#ecfeff")))
    t.setStyle(TableStyle(style))
    return t


def _pdf_styles():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    ss = getSampleStyleSheet()
    return (ParagraphStyle("h1", parent=ss["Title"], textColor=colors.HexColor("#0e7490"), fontSize=19),
            ParagraphStyle("h2", parent=ss["Heading2"], textColor=colors.HexColor("#0f172a")),
            ParagraphStyle("b", parent=ss["BodyText"], fontSize=9.5, leading=13),
            ParagraphStyle("s", parent=ss["BodyText"], fontSize=8, leading=10,
                           textColor=colors.HexColor("#475569")))


def _build_pdf(story, title: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                      bottomMargin=16 * mm, title=title).build(story)
    return buf.getvalue()


def period_pdf(start: date, end: date, ov: dict, daily: list[dict], err: dict) -> bytes:
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer

    h1, h2, body, small = _pdf_styles()
    story = [Paragraph(f"{APP_NAME} - Analytics report", h1),
             Paragraph(f"Period <b>{start}</b> to <b>{end}</b> · generated {fmt_dt(datetime.now(timezone.utc))}", body),
             Spacer(1, 6), Paragraph("Execution summary", h2)]
    total = ov["total"] or 0
    story.append(_pdf_table([
        ["Measure", "Value"], ["Total test runs", total],
        ["Successful runs", f"{ov['success']} ({_pct(ov['success'] / total if total else None)})"],
        ["Partial runs", ov["partial"]],
        ["Failed runs", f"{ov['failed']} ({_pct(ov['failed'] / total if total else None)})"],
        ["Average processing time", "n/a" if ov["avg_processing_time"] is None
         else f"{ov['avg_processing_time']:.2f} s"]], [80 * mm, 90 * mm]))
    story += [Paragraph("Prediction counts (what the models predicted)", h2), _pdf_table([
        ["Prediction", "Runs"], ["Human-like voice", ov["human_voice"]],
        ["AI-generated-like voice", ov["ai_voice"]], ["Legitimate-like transcript", ov["legitimate"]],
        ["Phishing-like transcript", ov["phishing"]], ["Transcript stage not run", ov["transcript_not_run"]]],
        [80 * mm, 90 * mm])]
    story.append(Paragraph("Errors by category", h2))
    story.append(_pdf_table([["Category", "Count"]] + [[err["labels"].get(k, k), v]
                                                       for k, v in err["categories"].items()],
                            [80 * mm, 90 * mm]))
    if daily:
        story.append(Paragraph("Daily breakdown", h2))
        story.append(_pdf_table([["Date", "Total", "Success", "Partial", "Failed"]] + [
            [str(d["period"]), d["total"], d["success"], d["partial"], d["failed"]] for d in daily[-60:]],
            [40 * mm, 30 * mm, 30 * mm, 30 * mm, 30 * mm]))
    story += [Spacer(1, 10), Paragraph(escape(DISCLAIMER), small)]
    return _build_pdf(story, f"{APP_NAME} analytics {start} to {end}")


# ----------------------------------------------------------- evaluation
def evaluation_json(model_eval: dict) -> bytes:
    def clean(r):
        return None if r is None else {k: (v.isoformat() if isinstance(v, (date, datetime)) else v)
                                       for k, v in r.items() if k != "id"}
    out = {"generator": f"{APP_NAME} {APP_VERSION}", "generated_at": datetime.now(timezone.utc).isoformat(),
           "note": "Formal evaluation results as imported by the project team. Validation and test are separate.",
           "stages": {str(s): {"title": d["title"], "positive_label": d["positive_label"],
                               "test": clean(d["test"]), "validation": clean(d["validation"])}
                      for s, d in model_eval["stages"].items()}}
    return json.dumps(out, indent=2, ensure_ascii=False).encode("utf-8")


def _metric_rows(r: dict) -> list[list]:
    return [["Accuracy", _pct(r["accuracy"])], ["Balanced accuracy", _pct(r["balanced_accuracy"])],
            ["Precision", _pct(r["precision_score"])], ["Recall", _pct(r["recall_score"])],
            ["F1-score", _pct(r["f1_score"])], ["Samples evaluated", r["n_eval_samples"]]]


def evaluation_pdf(model_eval: dict) -> bytes:
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer

    h1, h2, body, small = _pdf_styles()
    story = [Paragraph(f"{APP_NAME} - Model evaluation report", h1),
             Paragraph(f"Generated {fmt_dt(datetime.now(timezone.utc))}. Validation and test results are "
                       "reported separately and are never mixed.", body)]
    if not model_eval["available"]:
        story.append(Paragraph("No verified evaluation results have been imported yet.", h2))
    for st, d in model_eval["stages"].items():
        story.append(Paragraph(escape(d["title"]), h2))
        for split in ("test", "validation"):
            r = d[split]
            if r is None:
                story.append(Paragraph(f"<b>{split.title()} split:</b> not available.", body))
                continue
            story.append(Paragraph(
                f"<b>{split.title()} split</b> · model {escape(r['model_name'])} ({escape(r['model_version'])}) · "
                f"dataset {escape(r['dataset_name'])} {escape(r['dataset_version'])} · evaluated {r['evaluated_on']} · "
                f"metrics {escape(r['metrics_origin'].replace('_', ' '))}", body))
            story.append(_pdf_table([["Metric", f"{split.title()} value"]] + _metric_rows(r),
                                    [60 * mm, 60 * mm]))
            cm = r.get("confusion_matrix")
            if cm:
                a, b = r["class_labels"]
                story += [Spacer(1, 4), _pdf_table([["Actual \\ Predicted", a, b], [a, cm[0][0], cm[0][1]],
                                                    [b, cm[1][0], cm[1][1]]], [50 * mm, 40 * mm, 40 * mm])]
            story.append(Spacer(1, 8))
        story.append(Paragraph(f"Positive class for precision/recall/F1: <b>{escape(d['positive_label'])}</b>.", small))
    story += [Spacer(1, 10), Paragraph(escape(DISCLAIMER), small)]
    return _build_pdf(story, f"{APP_NAME} model evaluation")


__all__ = ["history_csv", "period_csv", "period_pdf", "evaluation_json", "evaluation_pdf", "fmt_bytes"]

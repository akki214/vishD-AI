"""Exports for a finished batch: CSV, JSON and a PDF report with charts."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from xml.sax.saxutils import escape

import pandas as pd

from backend import batch_analytics as ba
from backend.risk import LEVEL_COLORS, LEVEL_ORDER
from config.settings import APP_NAME, APP_VERSION

DISCLAIMER = ("Experimental prototype. The voice model and the transcript model were trained on controlled datasets "
              "and their probabilities are not calibrated. The rule engine is a heuristic. A risk score is a triage "
              "aid for human review - it does not verify caller identity or prove fraud.")

CSV_COLUMNS = ["file", "status", "risk_level", "risk_score", "rule_score", "ml_label", "ml_phish_prob",
               "voice_label", "p_ai", "p_human", "tactics", "duration_s", "transcript_source",
               "transcript_chars", "language", "processing_ms", "analysis_id", "saved", "error"]


def _tactic_labels(row: dict) -> str:
    return "; ".join(t.get("label", t.get("key", "")) for t in (row.get("tactics") or []))


def rows_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for r in rows:
        vals = []
        for c in CSV_COLUMNS:
            v = _tactic_labels(r) if c == "tactics" else r.get(c)
            vals.append("" if v is None else (round(v, 4) if isinstance(v, float) else v))
        w.writerow(vals)
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM keeps Hindi readable in Excel


def batch_json(rows: list[dict], summary: dict, insight_lines: list[str]) -> bytes:
    slim = []
    for r in rows:
        d = {k: v for k, v in r.items() if k not in ("envelope", "highlights")}
        slim.append(d)
    doc = {"report": {"generator": f"{APP_NAME} {APP_VERSION}", "created_at": datetime.now().isoformat(timespec="seconds"),
                      "files": len(rows)},
           "summary": summary, "insights": insight_lines, "calls": slim, "disclaimer": DISCLAIMER}
    return json.dumps(doc, indent=2, ensure_ascii=False, default=str).encode("utf-8")


def _latin(text: str | None) -> str:
    if not text:
        return "—"
    try:
        text.encode("latin-1")
        return text
    except UnicodeEncodeError:
        return "[non-Latin text - see CSV/JSON]"


# ------------------------------------------------------------------ charts (matplotlib, optional)
def _charts(df: pd.DataFrame, s: dict) -> list[tuple[str, bytes]]:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:  # noqa: BLE001 - PDF still works without charts
        return []
    out: list[tuple[str, bytes]] = []

    def save(fig, title: str) -> None:
        b = io.BytesIO()
        fig.savefig(b, format="png", dpi=150, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        out.append((title, b.getvalue()))

    lv = [(k, s["levels"][k]) for k in LEVEL_ORDER if s["levels"].get(k)]
    if lv:
        fig, ax = plt.subplots(figsize=(4.2, 3.4))
        ax.pie([v for _, v in lv], labels=[f"{k} ({v})" for k, v in lv], colors=[LEVEL_COLORS[k] for k, _ in lv],
               startangle=90, wedgeprops=dict(width=0.45, edgecolor="white"))
        ax.set_title("Risk level distribution")
        save(fig, "Risk level distribution")
    vc = [("Human", s["human_voice"], "#22d3ee"), ("AI-generated", s["ai_voice"], "#a78bfa")]
    vc = [x for x in vc if x[1]]
    if vc:
        fig, ax = plt.subplots(figsize=(4.2, 3.4))
        ax.pie([x[1] for x in vc], labels=[f"{x[0]} ({x[1]})" for x in vc], colors=[x[2] for x in vc],
               startangle=90, wedgeprops=dict(width=0.45, edgecolor="white"))
        ax.set_title("Voice authenticity (Stage 1)")
        save(fig, "Voice authenticity")
    h = ba.histogram_bins(df)
    if len(h) and h["calls"].sum():
        fig, ax = plt.subplots(figsize=(6.4, 3.2))
        ax.bar(h["bin"], h["calls"], color="#0891b2")
        ax.set_xlabel("Risk score"); ax.set_ylabel("Calls"); ax.set_title("Risk score distribution")
        save(fig, "Risk score distribution")
    top = df[df["risk_score"].notna()].sort_values("risk_score", ascending=False).head(15)
    if len(top):
        fig, ax = plt.subplots(figsize=(6.4, max(2.4, 0.3 * len(top) + 0.8)))
        ax.barh([_latin(f)[:34] for f in top["file"]][::-1], top["risk_score"][::-1],
                color=[LEVEL_COLORS.get(str(l), "#999") for l in top["risk_level"]][::-1])
        ax.set_xlim(0, 100); ax.set_xlabel("Risk score"); ax.set_title("Top calls by risk score")
        save(fig, "Top calls by risk")
    tc = ba.tactic_counts(df)
    if len(tc):
        fig, ax = plt.subplots(figsize=(6.4, max(2.2, 0.38 * len(tc) + 0.8)))
        ax.barh(tc["tactic"][::-1], tc["calls"][::-1], color="#fb7185")
        ax.set_xlabel("Calls containing the tactic"); ax.set_title("Scam tactics detected")
        save(fig, "Scam tactics detected")
    sc = df[df["p_ai"].notna() & df["risk_score"].notna()]
    if len(sc) >= 2:
        fig, ax = plt.subplots(figsize=(6.0, 3.8))
        ax.scatter(sc["p_ai"], sc["risk_score"], c=[LEVEL_COLORS.get(str(l), "#999") for l in sc["risk_level"]],
                   s=45, edgecolor="white")
        ax.axvline(0.7, ls="--", c="#999", lw=0.8); ax.axhline(45, ls="--", c="#999", lw=0.8)
        ax.set_xlabel("P(AI-generated voice)"); ax.set_ylabel("Risk score"); ax.set_xlim(0, 1); ax.set_ylim(0, 100)
        ax.set_title("Voice authenticity vs phishing risk")
        save(fig, "Voice vs risk")
    return out


def batch_pdf(rows: list[dict], summary: dict, insight_lines: list[str], df: pd.DataFrame | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    df = df if df is not None else ba.to_frame(rows)
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=colors.HexColor("#0e7490"), fontSize=21)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=colors.HexColor("#0f172a"))
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9.5, leading=13)
    cell = ParagraphStyle("c", parent=body, fontSize=7.6, leading=9.4)
    small = ParagraphStyle("s", parent=body, fontSize=8, textColor=colors.HexColor("#475569"))
    s = summary

    story = [Paragraph(f"{APP_NAME} — Batch Analysis Report", h1),
             Paragraph(f"Generated {datetime.now():%d %b %Y, %H:%M} · {s['total']} file(s)", body), Spacer(1, 8)]
    kp = [["Files analysed", f"{s['analysed']} / {s['total']}"],
          ["High + Critical risk", f"{s['high_critical']} of {s['assessed']} assessed"],
          ["Average / highest risk", "—" if s["avg_risk"] is None else f"{s['avg_risk']:.0f} / {s['max_risk']:.0f}"],
          ["AI-generated voices", f"{s['ai_voice']} of {s['analysed']}"],
          ["Without transcript (not assessed)", str(s["not_assessed"])],
          ["Total audio", f"{s['total_audio_minutes']:.1f} min"]]
    t = Table([[Paragraph(escape(a), body), Paragraph(f"<b>{escape(b)}</b>", body)] for a, b in kp],
              colWidths=[75 * mm, 95 * mm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#cbd5e1")),
                           ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#ecfeff"))]))
    story += [t, Paragraph("Key findings", h2)]
    story += [Paragraph("• " + escape(x), body) for x in insight_lines]

    charts = _charts(df, s)
    if charts:
        story += [Paragraph("Graphs", h2)]
        i = 0
        while i < len(charts):
            title, png = charts[i]
            # two small pies side by side
            if title in ("Risk level distribution", "Voice authenticity") and i + 1 < len(charts) \
                    and charts[i + 1][0] in ("Risk level distribution", "Voice authenticity"):
                imgs = [Image(io.BytesIO(charts[i][1]), width=80 * mm, height=65 * mm),
                        Image(io.BytesIO(charts[i + 1][1]), width=80 * mm, height=65 * mm)]
                story += [Table([imgs], colWidths=[88 * mm, 88 * mm]), Spacer(1, 6)]
                i += 2
                continue
            img = Image(io.BytesIO(png))
            ratio = img.imageHeight / img.imageWidth
            w = 150 * mm if title not in ("Voice vs risk",) else 125 * mm
            img.drawWidth, img.drawHeight = w, w * ratio
            story += [KeepTogether([img, Spacer(1, 6)])]
            i += 1

    story += [PageBreak(), Paragraph("All calls (highest risk first)", h2)]
    head = ["File", "Risk", "Score", "Voice", "P(AI)", "ML", "Tactics"]
    data = [[Paragraph(f"<b>{h}</b>", cell) for h in head]]
    for r in ba.triage(df).to_dict("records"):
        tx = "; ".join(TACT.get(k, k) for k in (r.get("tactic_keys") or [])) or ("—" if r["status"] in ba.ANALYSED else r.get("error") or r["status"])
        data.append([Paragraph(escape(_latin(r["file"])[:42]), cell), Paragraph(escape(str(r["risk_level"])), cell),
                     Paragraph("—" if pd.isna(r["risk_score"]) else f"{r['risk_score']:.0f}", cell),
                     Paragraph(escape(str(r["voice_label"] or "—")), cell),
                     Paragraph("—" if pd.isna(r["p_ai"]) else f"{r['p_ai']:.0%}", cell),
                     Paragraph("—" if pd.isna(r["ml_phish_prob"]) else f"{r['ml_phish_prob']:.0%}", cell),
                     Paragraph(escape(_latin(tx)[:90]), cell)])
    tb = Table(data, colWidths=[40 * mm, 18 * mm, 12 * mm, 22 * mm, 12 * mm, 12 * mm, 60 * mm], repeatRows=1)
    style = [("GRID", (0, 0), (-1, -1), .25, colors.HexColor("#cbd5e1")),
             ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#cffafe")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    for i, r in enumerate(ba.triage(df).to_dict("records"), start=1):
        c = LEVEL_COLORS.get(str(r["risk_level"]))
        if c and str(r["risk_level"]) in ("High", "Critical"):
            style.append(("BACKGROUND", (1, i), (1, i), colors.HexColor(c + "55")))
    tb.setStyle(TableStyle(style))
    story += [tb, Spacer(1, 10), Paragraph(escape(DISCLAIMER), small)]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm,
                      bottomMargin=14 * mm, title=f"{APP_NAME} batch report").build(story)
    return buf.getvalue()


from backend.phishing_rules import TACTIC_BY_KEY as _TK  # noqa: E402

TACT = {k: v.label for k, v in _TK.items()}

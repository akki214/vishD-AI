"""Pure-pandas analytics over a finished batch (no Streamlit, no database).

Everything here is computed from the real rows produced by ``backend.batch.run_batch``;
nothing is estimated or invented. Sentences returned by ``insights`` always quote real numbers.
"""
from __future__ import annotations

import math

import pandas as pd

from backend.phishing_rules import TACTIC_BY_KEY
from backend.risk import LEVEL_ORDER

ANALYSED = ("completed", "partial")


def to_frame(rows: list[dict]) -> pd.DataFrame:
    cols = ["file", "status", "error", "analysis_id", "language", "duration_s", "size_kb", "voice_label",
            "p_ai", "p_human", "transcript_source", "transcript_chars", "ml_label", "ml_phish_prob",
            "rule_score", "risk_score", "risk_level", "tactic_keys", "processing_ms", "saved", "rms",
            "silent_fraction"]
    df = pd.DataFrame(rows)
    for c in cols:
        if c not in df.columns:
            df[c] = None
    df = df[cols + [c for c in df.columns if c not in cols]].copy()
    for c in ("duration_s", "size_kb", "p_ai", "p_human", "ml_phish_prob", "rule_score", "risk_score",
              "processing_ms", "rms", "silent_fraction", "transcript_chars"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["risk_level"] = pd.Categorical(df["risk_level"].fillna("Not assessed"), categories=LEVEL_ORDER, ordered=True)
    return df


def _f(x) -> float | None:
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


def summary(df: pd.DataFrame, wall_seconds: float | None = None) -> dict:
    n = len(df)
    ok = df[df["status"].isin(ANALYSED)]
    lv = df["risk_level"].astype(str).value_counts()
    assessed = df[df["risk_score"].notna()]
    high = int(lv.get("High", 0) + lv.get("Critical", 0))
    voice = ok["voice_label"].value_counts()
    ai = int(voice.get("AI-generated", 0))
    both = int(((ok["p_ai"] >= 0.70) & (ok["risk_level"].astype(str).isin(["High", "Critical"]))).sum())
    out = {
        "total": n, "analysed": int(len(ok)), "completed": int((df["status"] == "completed").sum()),
        "partial": int((df["status"] == "partial").sum()), "failed": int((df["status"] == "failed").sum()),
        "invalid": int((df["status"] == "invalid").sum()),
        "levels": {k: int(lv.get(k, 0)) for k in LEVEL_ORDER},
        "assessed": int(len(assessed)), "not_assessed": int(lv.get("Not assessed", 0)),
        "high_critical": high,
        "high_critical_pct": None if len(assessed) == 0 else high / len(assessed),
        "avg_risk": _f(assessed["risk_score"].mean()) if len(assessed) else None,
        "median_risk": _f(assessed["risk_score"].median()) if len(assessed) else None,
        "max_risk": _f(assessed["risk_score"].max()) if len(assessed) else None,
        "human_voice": int(voice.get("human", 0)), "ai_voice": ai,
        "ai_voice_pct": None if len(ok) == 0 else ai / len(ok),
        "ai_and_high_risk": both,
        "ml_phishing_like": int((ok["ml_label"] == "phishing_like").sum()),
        "ml_legit_like": int((ok["ml_label"] == "legitimate_like").sum()),
        "with_transcript": int((df["transcript_chars"].fillna(0) > 0).sum()),
        "transcript_user": int((df["transcript_source"] == "user").sum()),
        "transcript_asr": int((df["transcript_source"] == "asr").sum()),
        "total_audio_minutes": _f(df["duration_s"].sum() / 60) if df["duration_s"].notna().any() else 0.0,
        "avg_duration_s": _f(df["duration_s"].mean()) if df["duration_s"].notna().any() else None,
        "avg_processing_s": _f(ok["processing_ms"].mean() / 1000) if len(ok) else None,
        "saved_to_db": int(df["saved"].fillna(False).astype(bool).sum()),
        "wall_seconds": wall_seconds,
        "files_per_minute": None if not wall_seconds else n / wall_seconds * 60,
    }
    both_signals = ok[(ok["ml_phish_prob"].notna()) & (ok["rule_score"].notna())]
    out["agreement_pct"] = None
    if len(both_signals):
        a = (both_signals["ml_phish_prob"] >= 0.5) == (both_signals["rule_score"] >= 40)
        out["agreement_pct"] = float(a.mean())
    return out


def tactic_counts(df: pd.DataFrame) -> pd.DataFrame:
    """One row per tactic: how many calls contained it."""
    counts: dict[str, int] = {}
    for keys in df["tactic_keys"]:
        for k in (keys or []):
            counts[k] = counts.get(k, 0) + 1
    rows = [{"key": k, "tactic": TACTIC_BY_KEY[k].label if k in TACTIC_BY_KEY else k, "calls": c}
            for k, c in counts.items()]
    out = pd.DataFrame(rows, columns=["key", "tactic", "calls"])
    return out.sort_values("calls", ascending=False).reset_index(drop=True)


def tactic_matrix(df: pd.DataFrame, top_n: int = 20) -> tuple[list[str], list[str], list[list[int]]]:
    """(file names, tactic labels, 0/1 matrix) for the riskiest ``top_n`` calls that triggered any tactic."""
    d = df[df["tactic_keys"].map(lambda k: bool(k))].sort_values("risk_score", ascending=False).head(top_n)
    keys = [t for t in TACTIC_BY_KEY if any(t in (k or []) for k in d["tactic_keys"])]
    z = [[1 if t in (ks or []) else 0 for t in keys] for ks in d["tactic_keys"]]
    return list(d["file"]), [TACTIC_BY_KEY[k].label for k in keys], z


def histogram_bins(df: pd.DataFrame, col: str = "risk_score", step: int = 10) -> pd.DataFrame:
    s = df[col].dropna()
    edges = list(range(0, 101, step))
    cut = pd.cut(s, bins=edges, include_lowest=True)
    counts = cut.value_counts(sort=False)
    return pd.DataFrame({"bin": [f"{int(i.left) if i.left > 0 else 0}-{int(i.right)}" for i in counts.index],
                         "calls": counts.values})


def triage(df: pd.DataFrame) -> pd.DataFrame:
    """Calls ordered by review priority: risk score first, then P(AI voice)."""
    d = df.copy()
    d["_r"] = d["risk_score"].fillna(-1)
    d["_a"] = d["p_ai"].fillna(-1)
    d = d.sort_values(["_r", "_a"], ascending=False).drop(columns=["_r", "_a"])
    return d.reset_index(drop=True)


def insights(df: pd.DataFrame, s: dict) -> list[str]:
    """Plain-language findings derived from the numbers above."""
    out: list[str] = []
    n = s["total"]
    out.append(f"{s['analysed']} of {n} files were analysed successfully"
               + (f"; {s['invalid']} rejected as invalid audio" if s["invalid"] else "")
               + (f"; {s['failed']} failed" if s["failed"] else "") + ".")
    if s["assessed"]:
        pct = s["high_critical_pct"] * 100
        out.append(f"{s['high_critical']} of {s['assessed']} assessed calls ({pct:.0f}%) are High or Critical risk "
                   f"(average risk {s['avg_risk']:.0f}/100, highest {s['max_risk']:.0f}).")
    if s["not_assessed"]:
        out.append(f"{s['not_assessed']} call(s) have no transcript, so phishing could not be assessed - "
                   "add transcripts or enable Faster-Whisper.")
    tc = tactic_counts(df)
    if len(tc):
        top = tc.iloc[0]
        share = top["calls"] / max(s["assessed"], 1) * 100
        out.append(f"Most common tactic: \"{top['tactic']}\" - present in {int(top['calls'])} call(s) ({share:.0f}% of assessed).")
        if len(tc) > 1:
            second = tc.iloc[1]
            out.append(f"Second most common: \"{second['tactic']}\" ({int(second['calls'])} call(s)).")
    if s["analysed"]:
        out.append(f"Voice check: {s['ai_voice']} of {s['analysed']} voices were classified AI-generated "
                   f"({(s['ai_voice_pct'] or 0) * 100:.0f}%), {s['human_voice']} human.")
    if s["ai_and_high_risk"]:
        out.append(f"{s['ai_and_high_risk']} call(s) combine an AI-generated-sounding voice with a High/Critical "
                   "scam-like script - review these first.")
    if s["agreement_pct"] is not None:
        out.append(f"The ML model and the rule engine agree on {s['agreement_pct'] * 100:.0f}% of transcribed calls.")
    d = df[df["p_ai"].notna() & df["risk_score"].notna()]
    if len(d) >= 5 and d["p_ai"].std() > 0 and d["risk_score"].std() > 0:
        r = float(d["p_ai"].corr(d["risk_score"]))
        word = "weak" if abs(r) < 0.3 else "moderate" if abs(r) < 0.6 else "strong"
        out.append(f"Correlation between AI-voice probability and risk score is {r:+.2f} ({word}) - "
                   "an AI voice is not the same as phishing.")
    if s["files_per_minute"]:
        out.append(f"Throughput: {s['files_per_minute']:.1f} files/minute "
                   f"({s['total_audio_minutes']:.1f} min of audio).")
    return out

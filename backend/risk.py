"""Combined call-risk assessment (voice authenticity + transcript ML + rule-based indicators).

The three signals stay visible on their own; this module only produces ONE triage score so a
reviewer with 50 calls knows which to listen to first. The formula is deliberately simple and
documented so it can be explained in a viva / audit:

    text_score   = max( 0.6*rules + 0.4*ml_phishing_probability*100 ,  0.85*rules )   (0-100)
                   (+8 when the ML model and the rules independently agree, both >= 60)
                   only the rules, or only the ML model, if the other one is unavailable
    voice_bonus  = +10 when Stage 1 says AI-generated with P >= 0.70 AND text_score >= 30
                   (a synthetic voice reading a scam-like script is a stronger vishing sign)
    risk_score   = min(100, text_score + voice_bonus)

Levels: <20 Low · <45 Medium · <70 High · >=70 Critical.
Without any transcript the call is "Not assessed": phishing cannot be judged from a voice alone,
so only an advisory note about the voice result is attached.
"""
from __future__ import annotations

from backend import phishing_rules

RISK_VERSION = "vishguard_risk_v1"
LEVELS = ("Low", "Medium", "High", "Critical")
LEVEL_ORDER = ["Not assessed", "Low", "Medium", "High", "Critical"]
LEVEL_COLORS = {"Low": "#34d399", "Medium": "#fbbf24", "High": "#fb923c", "Critical": "#ef4444",
                "Not assessed": "#8aa4c4"}
AI_VOICE_THRESHOLD = 0.70


def level_for(score: float) -> str:
    if score < 20:
        return "Low"
    if score < 45:
        return "Medium"
    if score < 70:
        return "High"
    return "Critical"


def assess(rules: dict | None, ml_phishing_prob: float | None, voice_ai_prob: float | None,
           voice_label: str | None = None) -> dict:
    """Build the combined assessment from already-computed signals."""
    has_rules = bool(rules and rules.get("has_text"))
    rule_score = float(rules["score"]) if has_rules else None
    ml_pct = None if ml_phishing_prob is None else float(ml_phishing_prob) * 100.0
    ai_voice = voice_ai_prob is not None and float(voice_ai_prob) >= AI_VOICE_THRESHOLD

    notes: list[str] = []
    if rule_score is None and ml_pct is None:
        note = "No transcript was available, so phishing risk could not be assessed."
        if ai_voice:
            note += " The voice looks AI-generated, which on its own is not evidence of phishing."
        return {"version": RISK_VERSION, "score": None, "level": "Not assessed", "text_score": None,
                "rule_score": None, "ml_score": None, "voice_bonus": 0, "agreement": False,
                "ai_voice": ai_voice, "tactics": [], "tactic_keys": [], "notes": [note]}

    if rule_score is not None and ml_pct is not None:
        text_score = max(0.6 * rule_score + 0.4 * ml_pct, 0.85 * rule_score)
        agreement = rule_score >= 60 and ml_pct >= 60
        if agreement:
            text_score += 8
            notes.append("The ML model and the rule engine independently flag this transcript.")
        elif rule_score < 15 and ml_pct >= 70:
            notes.append("The ML model leans phishing-like but no explicit scam tactic was found - "
                         "worth a manual look (the ML model is experimental).")
        elif rule_score >= 60 and ml_pct < 30:
            notes.append("Clear scam tactics were found even though the ML model scored it low.")
    else:
        text_score = rule_score if rule_score is not None else ml_pct
        agreement = False
        notes.append("Only the rule engine was available." if rule_score is not None
                     else "Only the ML model was available (no rule analysis).")

    bonus = 10 if (ai_voice and text_score >= 30) else 0
    if bonus:
        notes.append("AI-generated-sounding voice + scam-like script raises the risk (voice alone would not).")
    elif ai_voice:
        notes.append("Voice sounds AI-generated, but the content shows little scam activity.")
    score = int(round(min(100.0, text_score + bonus)))
    tactics = list((rules or {}).get("tactics", []))
    return {"version": RISK_VERSION, "score": score, "level": level_for(score),
            "text_score": round(text_score, 1), "rule_score": rule_score, "ml_score": ml_pct,
            "voice_bonus": bonus, "agreement": agreement, "ai_voice": ai_voice,
            "tactics": tactics, "tactic_keys": [t["key"] for t in tactics], "notes": notes}


def assess_transcript(text: str | None, ml_phishing_prob: float | None, voice_ai_prob: float | None,
                      voice_label: str | None = None, keep_evidence: bool = True) -> dict:
    """Convenience wrapper: run the rule engine on ``text`` and combine."""
    rules = phishing_rules.analyze_text(text)
    out = assess(rules, ml_phishing_prob, voice_ai_prob, voice_label)
    out["highlights"] = rules["highlights"]
    if not keep_evidence:
        out = phishing_rules.strip_text_evidence(out)
        out["highlights"] = []
    return out

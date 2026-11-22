"""Explainable phishing / vishing indicator engine (English, Hindi and Hinglish).

This is a transparent, rule-based layer that runs next to the supplied Stage 2 ML model.
It looks for well-known social-engineering tactics in a call transcript, for example a request
for an OTP, a threat of account blocking, impersonation of a bank or police officer, a request
to install a remote-access app, or pressure to keep the call secret.

Every hit is reported with the exact phrase that triggered it, so a reviewer can see *why* a call
was flagged. It is a heuristic screening aid - it does not prove fraud and it is not a replacement
for the ML model; the two are combined in ``backend/risk.py``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape

RULES_VERSION = "vishguard_rules_v1"


@dataclass(frozen=True)
class Tactic:
    key: str
    label: str
    weight: float          # probability-like strength of ONE hit (0..1)
    color: str             # used for transcript highlighting
    why: str               # one-line explanation shown to reviewers
    patterns: tuple[str, ...]


# NOTE: Latin patterns carry their own \b. Devanagari is matched as a plain substring because
# Python's \b does not behave reliably around Devanagari combining marks.
TACTICS: tuple[Tactic, ...] = (
    Tactic(
        "credential_request", "Asks for OTP / PIN / card details", 0.45, "#fb7185",
        "Legitimate banks never ask callers to read out an OTP, PIN, CVV or password.",
        (r"\bo\s?t\s?p\b", r"\bone[- ]time (?:password|pin|code)\b", r"\bverification code\b",
         r"\b(?:cvv|cvc)\b", r"\bpin\b", r"\bpassword\b", r"\bpasscode\b", r"\bnet ?banking\b",
         r"\bcard (?:number|details|no)\b", r"\b(?:debit|credit|atm) card\b", r"\baadh?aar\b",
         r"\bpan (?:card|number)\b", r"\bexpiry date\b", r"\bupi pin\b",
         r"ओटीपी", r"ओ\s?टी\s?पी", r"पासवर्ड", r"कार्ड\s?(?:नंबर|नं|डिटेल)", r"सीवीवी", r"पिन\s?(?:नंबर|बताइ|बताएं)",
         r"आधार", r"पैन\s?(?:कार्ड|नंबर)", r"एटीएम", r"डेबिट कार्ड", r"क्रेडिट कार्ड",
         r"\botp (?:bata|share|de|batao|bataiye|dijiye)\w*", r"\bcard number bata\w*")),
    Tactic(
        "threat", "Threat / fear (blocked account, arrest, legal action)", 0.30, "#f97316",
        "Scammers create fear so the victim acts without thinking.",
        (r"\b(?:account|card|sim|number|service)\b[^.!?\n]{0,40}\b(?:block(?:ed)?|suspend(?:ed)?|freez\w*|clos(?:ed|ure)|deactivat\w*|terminat\w*)\b",
         r"\b(?:block(?:ed)?|suspend(?:ed)?|deactivat\w*)\b", r"\barrest\w*", r"\bwarrant\b", r"\blegal action\b",
         r"\bcase (?:has been )?(?:registered|filed)\b", r"\bfir\b", r"\bmoney laundering\b", r"\bpenalty\b",
         r"\bfine\b", r"\bcourt\b", r"\bpolice (?:case|complaint)\b", r"\billegal\b", r"\bdrugs?\b",
         r"बंद हो\s?(?:जाएगा|जाएगी|जायेगा|जायेगी)", r"ब्लॉक", r"सस्पेंड", r"गिरफ्तार", r"वारंट", r"कानूनी (?:कार्रवाई|कार्यवाही)",
         r"केस दर्ज", r"एफआईआर", r"जुर्माना", r"मनी लॉन्ड्रिंग", r"फ्रीज",
         r"\b(?:band|block) ho jaa?ye?ga\b", r"\bgirftar\w*", r"\bwarrant nikla\b")),
    Tactic(
        "urgency", "Artificial urgency / pressure", 0.18, "#fbbf24",
        "Pressure to act 'right now' leaves no time to verify the caller.",
        (r"\bimmediately\b", r"\bright now\b", r"\burgent(?:ly)?\b", r"\bat once\b", r"\bwithin (?:\d+|one|two|few) (?:hours?|minutes?|mins?)\b",
         r"\bwithin 24 hours\b", r"\blast (?:chance|warning|reminder)\b", r"\bexpire[sd]? (?:today|soon)\b", r"\bdo it now\b",
         r"\bbefore (?:midnight|end of (?:the )?day)\b", r"\btoday itself\b",
         r"तुरंत", r"फौरन", r"जल्दी", r"अभी\s", r"आज ही", r"आज रात", r"अंतिम (?:मौका|चेतावनी)", r"\b(?:abhi|turant|jaldi|foran)\b",
         r"\baaj hi\b")),
    Tactic(
        "authority", "Impersonates bank / police / government", 0.15, "#a78bfa",
        "Claims of authority are used to make the request feel official.",
        (r"\b(?:rbi|reserve bank)\b", r"\bbank (?:manager|officer|executive|representative|official)\b", r"\bcustomer (?:care|support|service)\b",
         r"\b(?:sbi|hdfc|icici|axis|pnb|kotak|paytm|phonepe|google ?pay)\b", r"\b(?:cbi|ncb|ed|nia)\b officer", r"\bcyber (?:crime|cell|police)\b",
         r"\bpolice (?:officer|station|inspector)\b", r"\bincome tax\b", r"\bcustoms\b", r"\btrai\b", r"\bcourier\b", r"\bfedex\b", r"\bdhl\b",
         r"\bgovernment\b", r"\bofficer\b", r"\binspector\b", r"\bnodal\b", r"\bsupreme court\b",
         r"आरबीआई", r"बैंक (?:मैनेजर|अधिकारी|से बोल)", r"कस्टमर केयर", r"एसबीआई", r"एचडीएफसी", r"आईसीआईसीआई", r"पुलिस", r"सीबीआई",
         r"साइबर (?:क्राइम|सेल)", r"इनकम टैक्स", r"कस्टम", r"ट्राई", r"कूरियर", r"अधिकारी", r"इंस्पेक्टर", r"बैंक")),
    Tactic(
        "lure", "Prize / refund / KYC lure", 0.22, "#22d3ee",
        "Fake rewards, refunds and KYC updates are the most common hooks.",
        (r"\blotter(?:y|ies)\b", r"\bprize\b", r"\bwinner\b", r"\bcongratulations\b", r"\bcash ?back\b", r"\brefund\b", r"\bkyc\b",
         r"\bloan (?:approved|offer|sanctioned)\b", r"\bpre-?approved\b", r"\blucky draw\b", r"\bgift\b", r"\breward points?\b", r"\bcredit limit\b",
         r"\bwork from home\b", r"\binvestment (?:scheme|opportunity)\b", r"\bdouble your money\b", r"\bguaranteed returns?\b",
         r"लॉटरी", r"इनाम", r"बधाई", r"कैशबैक", r"रिफंड", r"केवाईसी", r"लोन (?:पास|मंजूर|स्वीकृत)", r"रिवॉर्ड", r"गिफ्ट",
         r"\bkyc update\b", r"\binaam\b")),
    Tactic(
        "remote_access", "Asks to install a remote-access / unknown app", 0.45, "#ef4444",
        "Remote-access apps let a scammer see and control the victim's phone and banking apps.",
        (r"\bany ?desk\b", r"\bteam ?viewer\b", r"\bquick ?support\b", r"\bscreen ?shar\w*", r"\bremote (?:access|support|control)\b",
         r"\b(?:install|download)\b[^.!?\n]{0,30}\b(?:app|application|apk|software)\b", r"\b\.apk\b", r"\bplay ?store\b",
         r"एनीडेस्क", r"टीमव्यूअर", r"स्क्रीन शेयर", r"ऐप (?:डाउनलोड|इंस्टॉल)", r"एप्लीकेशन (?:डाउनलोड|इंस्टॉल)", r"डाउनलोड कीजिए", r"इंस्टॉल कीजिए")),
    Tactic(
        "payment_request", "Asks for a payment / money transfer", 0.35, "#e11d48",
        "Requests to send money to 'verify' or 'secure' an account are a classic scam step.",
        (r"\b(?:transfer|send|deposit|pay)\b[^.!?\n]{0,30}\b(?:money|amount|rupees|rs\.?|inr|fee|charges?|funds?)\b",
         r"\bprocessing fee\b", r"\bregistration fee\b", r"\bsecurity deposit\b", r"\bgift cards?\b", r"\bupi\b", r"\bqr code\b",
         r"\bwestern union\b", r"\bbitcoin\b|\bcrypto\b", r"\bsafe account\b", r"\brtgs\b|\bneft\b|\bimps\b",
         r"पैसे? (?:भेज|ट्रांसफर|जमा)", r"रकम (?:भेज|ट्रांसफर|जमा)", r"ट्रांसफर (?:कर|कीजिए|करें)", r"यूपीआई", r"प्रोसेसिंग फीस", r"रजिस्ट्रेशन फीस",
         r"गिफ्ट कार्ड", r"सुरक्षित खाते", r"\bpaise (?:bhej|transfer)\w*", r"\bpayment karo\b")),
    Tactic(
        "secrecy", "Demands secrecy / keeps the victim on the line", 0.30, "#8b5cf6",
        "Isolating the victim stops family or the bank from warning them.",
        (r"\b(?:do not|don'?t|never) (?:tell|share|inform|disclose|disconnect|hang up|cut)\b", r"\bkeep (?:this|it) (?:secret|confidential)\b",
         r"\bstay on the (?:line|call)\b", r"\bconfidential\b", r"\bdo not (?:call|contact) (?:your )?(?:bank|family|anyone)\b", r"\bdigital arrest\b",
         r"किसी को (?:मत|न|नहीं) बता", r"किसी से (?:मत|न) (?:कहिए|कहें|बात)", r"फोन (?:मत|ना|न) काट", r"कॉल (?:मत|ना|न) काट", r"लाइन पर बने रह",
         r"गोपनीय", r"डिजिटल अरेस्ट", r"\bkisi ko mat bata\w*")),
    Tactic(
        "link", "Suspicious link / short URL", 0.20, "#38bdf8",
        "Links in unsolicited calls or follow-up SMS often lead to credential-stealing pages.",
        (r"https?://\S+", r"\bwww\.\S+", r"\b(?:bit\.ly|tinyurl\.com|t\.co|goo\.gl|cutt\.ly)\b", r"\bclick (?:on )?(?:the )?link\b", r"\blink (?:sent|bheja)\b",
         r"लिंक (?:पर|भेज)", r"क्लिक कीजिए", r"क्लिक करें")),
)

TACTIC_BY_KEY = {t.key: t for t in TACTICS}
_COMPILED = {t.key: [re.compile(p, re.IGNORECASE | re.UNICODE) for p in t.patterns] for t in TACTICS}

MAX_TEXT_CHARS = 20000
MAX_SNIPPETS_PER_TACTIC = 4


def _snippet(text: str, start: int, end: int, pad: int = 28) -> str:
    a, b = max(0, start - pad), min(len(text), end + pad)
    s = text[a:b].replace("\n", " ").strip()
    return ("…" if a > 0 else "") + s + ("…" if b < len(text) else "")


def analyze_text(text: str | None) -> dict:
    """Scan a transcript. Returns a JSON-serialisable dict (see keys below).

    score        0-100 heuristic strength of social-engineering indicators (noisy-OR of tactic weights)
    tactics      list of tactics found, strongest first (key, label, why, hits, matches, snippets)
    highlights   [{start, end, key}] character spans for highlighting the transcript
    """
    base = {"version": RULES_VERSION, "score": 0, "level": "none", "tactics": [], "highlights": [],
            "tactic_keys": [], "total_hits": 0, "analysed_chars": 0, "has_text": False}
    if not isinstance(text, str) or not text.strip():
        return base
    text = text[:MAX_TEXT_CHARS]
    found: list[dict] = []
    spans: list[tuple[int, int, str]] = []
    for t in TACTICS:
        hits: list[tuple[int, int]] = []
        for rx in _COMPILED[t.key]:
            for m in rx.finditer(text):
                if m.end() > m.start():
                    hits.append((m.start(), m.end()))
        if not hits:
            continue
        # de-duplicate overlapping hits inside the tactic (keep the longest)
        hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
        merged: list[tuple[int, int]] = []
        for h in hits:
            if merged and h[0] < merged[-1][1]:
                if h[1] > merged[-1][1]:
                    merged[-1] = (merged[-1][0], h[1])
                continue
            merged.append(h)
        n = len(merged)
        strength = min(0.9, t.weight * (1 + 0.15 * (min(n, 4) - 1)))
        phrases = []
        for s, e in merged:
            ph = text[s:e].strip()
            if ph.lower() not in [p.lower() for p in phrases]:
                phrases.append(ph)
        found.append({"key": t.key, "label": t.label, "why": t.why, "weight": t.weight,
                      "strength": round(strength, 3), "hits": n, "matches": phrases[:8],
                      "snippets": [_snippet(text, s, e) for s, e in merged[:MAX_SNIPPETS_PER_TACTIC]]})
        spans += [(s, e, t.key) for s, e in merged]
    if not found:
        base.update(has_text=True, analysed_chars=len(text))
        return base
    keep = 1.0
    for f in found:
        keep *= 1.0 - f["strength"]
    score = int(round(100 * (1.0 - keep)))
    found.sort(key=lambda f: f["strength"], reverse=True)
    spans.sort()
    return {"version": RULES_VERSION, "score": score, "level": level_for(score), "tactics": found,
            "tactic_keys": [f["key"] for f in found], "total_hits": sum(f["hits"] for f in found),
            "highlights": [{"start": s, "end": e, "key": k} for s, e, k in spans],
            "analysed_chars": len(text), "has_text": True}


def level_for(score: float) -> str:
    if score <= 0:
        return "none"
    if score < 25:
        return "low"
    if score < 50:
        return "medium"
    if score < 75:
        return "high"
    return "critical"


def strip_text_evidence(result: dict) -> dict:
    """Return a copy without any transcript fragments (used when transcript storage is switched off)."""
    out = dict(result)
    out["highlights"] = []
    out["tactics"] = [{k: v for k, v in t.items() if k not in ("matches", "snippets")}
                      for t in result.get("tactics", [])]
    return out


def highlight_html(text: str, highlights: list[dict], max_chars: int = 4000) -> str:
    """HTML-escaped transcript with coloured <mark> tags (safe to render with unsafe_allow_html)."""
    text = (text or "")[:max_chars]
    out: list[str] = []
    pos = 0
    for h in sorted(highlights or [], key=lambda x: x["start"]):
        s, e = int(h["start"]), min(int(h["end"]), len(text))
        if s < pos or s >= len(text):
            continue
        tac = TACTIC_BY_KEY.get(h.get("key"))
        color = tac.color if tac else "#fbbf24"
        title = escape(tac.label if tac else "indicator", quote=True)
        out.append(escape(text[pos:s]))
        out.append(f'<mark title="{title}" style="background:{color}33;color:#fff;border-bottom:2px solid {color};'
                   f'border-radius:3px;padding:0 2px">{escape(text[s:e])}</mark>')
        pos = e
    out.append(escape(text[pos:]))
    return "".join(out).replace("\n", "<br>")

import pytest

from backend import phishing_rules as pr, risk

CASES = [
    ("Your account will be blocked today. Please share your OTP and card number immediately.", {"credential_request", "threat", "urgency"}, 60),
    ("आपका बैंक खाता आज बंद हो जाएगा। कृपया अभी अपना OTP और कार्ड नंबर बताइए।", {"credential_request", "threat"}, 60),
    ("Sir main SBI se bol raha hu, KYC update karna hai, abhi OTP bataiye warna account band ho jayega", {"credential_request", "lure", "authority"}, 60),
    ("Install AnyDesk now and do not tell anyone. Transfer the fee via UPI.", {"remote_access", "secrecy", "payment_request"}, 75),
]


@pytest.mark.parametrize("text,expected,min_score", CASES)
def test_scam_texts_flagged(text, expected, min_score):
    r = pr.analyze_text(text)
    assert expected <= set(r["tactic_keys"]) and r["score"] >= min_score


@pytest.mark.parametrize("text", [
    "Hello, I am calling to confirm your appointment tomorrow at ten in the morning.",
    "नमस्ते, आपकी कल की अपॉइंटमेंट की पुष्टि के लिए फोन किया है।",
    "Hi mom, I will be late for dinner tonight. Love you.", "", None, "   "])
def test_benign_or_empty_not_flagged(text):
    r = pr.analyze_text(text)
    assert r["score"] == 0 and r["tactics"] == []


def test_highlight_html_is_escaped():
    t = "<script>alert(1)</script> share your OTP"
    h = pr.highlight_html(t, pr.analyze_text(t)["highlights"])
    assert "<script>" not in h and "&lt;script&gt;" in h and "<mark" in h


def test_strip_evidence():
    r = pr.strip_text_evidence(pr.analyze_text("share your OTP now"))
    assert r["highlights"] == [] and all("snippets" not in t for t in r["tactics"])


def test_risk_combination_rules():
    scam = "Share your OTP and card number immediately or your account will be blocked"
    hi = risk.assess_transcript(scam, 0.9, 0.9)
    lo = risk.assess_transcript("see you at lunch tomorrow", 0.05, 0.1)
    none = risk.assess_transcript(None, None, 0.95)
    assert hi["level"] == "Critical" and hi["voice_bonus"] == 10 and hi["agreement"]
    assert lo["level"] == "Low" and none["level"] == "Not assessed" and none["score"] is None
    # an AI voice alone (benign script) must NOT raise the score
    assert risk.assess_transcript("see you at lunch", 0.05, 0.99)["voice_bonus"] == 0
    # explicit tactics are not diluted by a low ML score
    assert risk.assess_transcript(scam, 0.01, 0.1)["score"] >= 60

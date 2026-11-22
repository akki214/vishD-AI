"""Create a SYNTHETIC demo batch: N short WAV files + transcripts.csv (+ a ZIP of both).

IMPORTANT: the audio is generated tones/noise, NOT real speech. It exists only so the batch pipeline,
graphs and exports can be demonstrated without real recordings. The Stage 1 voice predictions on such audio are
meaningless. The transcripts are invented scenario texts used to exercise the phishing detector.

    python tools/generate_demo_calls.py --count 45 --out demo_data
"""
from __future__ import annotations

import argparse
import csv
import random
import wave
import zipfile
from pathlib import Path

import numpy as np

PHISHING = [
    "Your account will be blocked today. Please share your OTP and card number immediately so we can secure it.",
    "This is the bank manager. We detected a suspicious transaction. Tell me the OTP you just received to cancel it.",
    "आपका बैंक खाता आज बंद हो जाएगा। कृपया अभी अपना OTP और कार्ड नंबर बताइए ताकि हम आपका खाता सुरक्षित कर सकें।",
    "Sir main SBI se bol raha hu, aapka KYC update karna hai, abhi OTP bataiye warna account band ho jayega.",
    "Congratulations! You have won a lottery prize of five lakh rupees. Pay the processing fee by UPI to claim it.",
    "This is customs. A parcel in your name contains drugs. Do not tell anyone and stay on the line, we will transfer you to a CBI officer.",
    "Please install AnyDesk now so our executive can fix your refund. Share the screen and enter your UPI PIN.",
    "आपके नाम पर वारंट जारी हुआ है। किसी को मत बताइए और फोन मत काटिए। तुरंत पैसे ट्रांसफर कीजिए।",
    "Your KYC has expired and your SIM will be deactivated within 24 hours. Click the link http://bit.ly/kyc-now and enter your Aadhaar and card details.",
    "We are calling from income tax department. Legal action will be taken today. Send the fine via gift cards immediately.",
    "Your credit card limit is increased, pre-approved loan offer. Share your CVV and expiry date to activate it right now.",
    "बधाई हो! आपने कैशबैक इनाम जीता है। इनाम पाने के लिए अपना यूपीआई पिन और कार्ड नंबर बताइए।",
    "This is a last warning. Your electricity will be disconnected tonight. Download the app from this link and pay immediately.",
    "Sir your courier is held by customs. Transfer the security deposit to the safe account and do not disconnect the call.",
    "Aapka debit card block ho jayega. Turant card number aur OTP bataiye, kisi ko mat batana.",
]
LEGIT = [
    "Hello, I am calling to confirm your appointment tomorrow at ten in the morning. Will that time work for you?",
    "नमस्ते, आपकी कल की अपॉइंटमेंट की पुष्टि के लिए फोन किया है। कृपया बताइए कि क्या आप सुबह दस बजे आ सकेंगे?",
    "Hi, this is the library. The book you reserved has arrived and you can collect it any time this week.",
    "Hey, are we still meeting for lunch on Saturday? Let me know which restaurant you prefer.",
    "Good afternoon, your delivery will arrive between two and four. Please keep your phone nearby.",
    "नमस्ते, मैं स्कूल से बोल रही हूँ। अभिभावक बैठक शनिवार को सुबह ग्यारह बजे है, कृपया समय पर आइए।",
    "Hi mom, I will be late for dinner tonight. Please start without me and save me a plate.",
    "Hello, this is a reminder that your dental check-up is next Monday. Reply to this call to reschedule if needed.",
    "Thank you for contacting customer support. Your complaint has been resolved and no further action is required from you.",
    "आपका बिजली का बिल जमा हो गया है, धन्यवाद। कोई और जानकारी चाहिए तो कृपया हमारी वेबसाइट देखिए।",
    "Hi, just checking if the project meeting can be moved to Thursday afternoon. Let me know what works for you.",
    "Welcome back! Your table for four is booked for seven thirty tonight. See you then.",
    "Namaste, main aapke bhai ka dost bol raha hu. Wo kal Delhi se aa rahe hain, station pe le lena.",
    "Hello, we would like to schedule your annual vehicle service. Please call us back at your convenience.",
    "Good morning, your parcel has been delivered to the reception. Please collect it when you are free.",
]


def tone(seconds: float, sr: int, rng: random.Random, f0: float) -> np.ndarray:
    n = int(seconds * sr)
    t = np.arange(n) / sr
    vib = 1 + 0.02 * np.sin(2 * np.pi * rng.uniform(4, 6) * t)
    sig = sum((1 / k) * np.sin(2 * np.pi * f0 * k * t * vib) for k in range(1, 7))
    env = 0.5 * (1 + np.sin(2 * np.pi * rng.uniform(1.5, 3) * t))      # syllable-like amplitude pulses
    sig = sig * (0.3 + 0.7 * env) + 0.02 * np.random.default_rng(rng.randint(0, 9999)).standard_normal(n)
    return (0.45 * sig / max(1e-9, np.max(np.abs(sig)))).astype(np.float32)


def write_wav(path: Path, y: np.ndarray, sr: int = 16000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((y * 32767).astype("<i2").tobytes())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=45)
    ap.add_argument("--out", default="demo_data")
    ap.add_argument("--seconds", type=float, default=2.5)
    a = ap.parse_args()
    rng = random.Random(7)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    pool = [("phish", t) for t in PHISHING] + [("legit", t) for t in LEGIT]
    rows = []
    for i in range(a.count):
        kind, text = pool[i % len(pool)] if i < len(pool) else rng.choice(pool)
        name = f"call_{i + 1:03d}_{kind}.wav"
        write_wav(out / name, tone(a.seconds, 16000, rng, rng.uniform(95, 240)))
        rows.append((name, text))
    with open(out / "transcripts.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh); w.writerow(["filename", "transcript"]); w.writerows(rows)
    with zipfile.ZipFile(out / "demo_calls.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.glob("call_*.wav")):
            z.write(f, f.name)
        z.write(out / "transcripts.csv", "transcripts.csv")
    print(f"Wrote {a.count} synthetic WAVs + transcripts.csv + demo_calls.zip to {out}/")


if __name__ == "__main__":
    main()

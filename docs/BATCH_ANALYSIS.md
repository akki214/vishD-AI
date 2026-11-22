# Batch Analysis & Phishing Detection

## What it does
Upload **40-50 call recordings at once** (limit 200 per batch). For every file VISHGUARD runs the same pipeline as the single-file page
(validation → Stage 1 voice authenticity → transcript → Stage 2 ML → rule engine) and then builds:

| Output | Where |
|---|---|
| KPI cards (analysed, High+Critical, avg risk, AI voices, throughput) | *Batch Analysis* page |
| Key findings in plain language (every sentence quotes real numbers) | page + PDF + JSON |
| 10 graphs: risk-level donut, voice donut, risk histogram, top-15 riskiest calls, tactic frequency, voice-vs-risk scatter, tactic heat-map, ML-vs-rules agreement, duration histogram, processing time | *Graphs* tab (PDF contains the main ones) |
| Triage list sorted by review priority, filter by level / file name | *Triage* tab |
| Per-call drill-down: gauge, probabilities, matched scam phrases, highlighted transcript, waveform | *Call detail* tab |
| Exports: CSV (Excel-safe Hindi), JSON, PDF with graphs | *Export* tab |

## Uploading
* Select many files in the uploader (Ctrl/Shift-click) or drag a whole folder's files; **or** upload one `.zip`.
* Transcripts (optional but needed for phishing assessment unless ASR is on):
  * `call_01.txt` next to `call_01.wav`, or
  * one `transcripts.csv` with columns `filename,transcript`.
* Duplicates (same content) are skipped, same-name different-content files are kept as `name (2).wav`, invalid / corrupt files become an
  `invalid` row with the reason - **one bad file never stops the batch**.
* ZIP safety: only audio / txt / csv entries are read, directory tricks are flattened, compression-ratio and total-size limits apply.

## Phishing detection (3 signals, always shown separately)
1. **Stage 1** - human vs AI-generated voice (supplied SVM).
2. **Stage 2** - phishing-like vs legitimate-like transcript (supplied TF-IDF + LR, experimental).
3. **Rule engine** (`backend/phishing_rules.py`) - explainable detection of 9 social-engineering tactics in English, Hindi and Hinglish:
   OTP/PIN/card requests · threats (block / arrest / legal) · urgency · bank/police/government impersonation · prize/refund/KYC lures ·
   remote-access apps (AnyDesk…) · payment requests (UPI / gift cards / "safe account") · secrecy ("don't tell anyone", digital arrest) · suspicious links.
   Every hit shows the exact phrase that triggered it.

**Combined risk score** (`backend/risk.py`, 0-100):
```
text  = max(0.6*rules + 0.4*ML%, 0.85*rules)   (+8 if both >= 60)       # only one signal available -> that one
voice = +10 if Stage-1 says AI-generated (P >= 0.70) AND text >= 30        # AI voice alone never raises the score
risk  = min(100, text + voice)         Low <20 · Medium <45 · High <70 · Critical >=70
```
No transcript → **Not assessed** (a voice alone cannot prove phishing).

## Performance tips
* *Parallel workers* (1-4) speed up Stage 1; automatic transcription always runs one file at a time.
* Faster-Whisper `small` on CPU is roughly real-time; for 50 long calls prefer providing transcripts or use `ASR_DEVICE=cuda`.
* Raise `MAX_UPLOAD_MB` / the 200 MB Streamlit limit (`.streamlit/config.toml → server.maxUploadSize`) for very large ZIPs.

## Demo data
`python tools/generate_demo_calls.py --count 45 --out demo_data` creates 45 **synthetic** WAV files (tones, *not speech*) plus
`transcripts.csv` and `demo_calls.zip`. Use it to demonstrate the workflow; Stage 1 predictions on such audio are meaningless, the
phishing analysis works on the invented transcripts. Do not present these numbers as model accuracy.

## Limitations (state them in the viva)
* The rule engine is a keyword/pattern heuristic: it can miss paraphrased scams and flag harmless calls that mention banks or OTPs.
  It was written against typical Indian vishing scripts, not validated on a real labelled call corpus.
* Stage 2 was trained on synthetic gTTS data. In our check with scikit-learn 1.9 (the project pins 1.6.1) it did not flag any of
  15 obvious scam scripts - verify it on your machine with `scikit-learn==1.6.1` and rely on the rule engine meanwhile.
* ASR errors propagate into the phishing result. Scores are triage aids, not proof of fraud.

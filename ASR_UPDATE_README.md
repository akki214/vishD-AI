# VISHGUARD AI — ASR (Faster-Whisper) Update

Is update ke baad Stage 2 ke liye transcript **khud ban jaata hai**: agar Analyze page par
transcript box khali hai, to audio Faster-Whisper se Hindi text me convert hota hai aur
phir Stage 2 (phishing risk) chalta hai. Aapka paste kiya hua transcript hamesha pehle use hota hai.

## Install (Windows / PowerShell)
1. Is zip ko **vishguard_ai project folder ke upar extract** karo (files overwrite hongi).
   Zip ke andar already `vishguard_ai/` folder hai, isliye project ke parent folder me extract karo
   ya andar ki files copy karke project me paste karo (Replace all).
2. Virtual environment activate karke:
       pip install -r requirements.txt
3. (Optional) `.env` me ye lines add karo (defaults CPU ke liye theek hain):
       ASR_ENABLED=true
       ASR_MODEL_SIZE=small
       ASR_DEVICE=cpu
       ASR_COMPUTE_TYPE=int8
   NVIDIA GPU + CUDA ho to: ASR_DEVICE=cuda, ASR_COMPUTE_TYPE=float16
4. Tests:   python -m pytest -q
5. Run:     streamlit run app.py

**Pehli baar** Whisper "small" model internet se download hota hai (~500 MB), isliye pehla analysis
slow hoga. Uske baad model cache me rehta hai.

## Kya badla
| File | Change |
|---|---|
| backend/asr.py (NEW) | Faster-Whisper engine (lazy load, whole file, Hindi hint) |
| backend/pipeline.py | `auto_transcribe` option; transcript source (user / asr) save hota hai |
| config/settings.py | ASR_* settings |
| frontend/pages/analyze.py | "Auto-transcribe" checkbox |
| frontend/result_view.py | Transcript tab me source badge + language info |
| frontend/pages/model_center.py | Speech-to-text status section |
| frontend/pages/system_status.py | faster-whisper version dikhta hai |
| api/main.py | `/analyze` me `auto_transcribe` form field (default true) |
| requirements.txt, .env.example | faster-whisper + ASR variables |
| tests/test_asr.py (NEW) | 6 naye tests |

Database schema me **koi change nahi** hai (transcript source `details` JSON me save hota hai).
Models (`models/` folder) bilkul unchanged hain.

## Dhyan rakhne wali baatein
* ASR galtiyan kar sakta hai, isliye result me warning dikhti hai ki transcript auto-generated hai.
* ASR fail ho jaye to Stage 2 "Not run" rehta hai — koi nakli prediction nahi banti.
* Transcript Settings me "store transcripts" ON ho tabhi DB me save hota hai.
* Models controlled/synthetic data par trained hain; result ko fraud ka proof na maanein.

from __future__ import annotations

import streamlit as st

from config.settings import APP_NAME, APP_VERSION, team_info
from frontend import components as ui
from frontend import theme


def render() -> None:
    ui.page_header("About", f"{APP_NAME} v{APP_VERSION} — architecture, technology and responsible-AI notes.")
    st.markdown("#### Architecture")
    st.markdown("""<div class="vg-flow">
      <span class="n">Upload / Mic</span><span class="a">→</span>
      <span class="n">Validate<br><small>format · size · duration</small></span><span class="a">→</span>
      <span class="n">Preprocess<br><small>16 kHz mono · 40 MFCC stats</small></span><span class="a">→</span>
      <span class="n">Stage 1 · SVM<br><small>human vs AI voice</small></span><span class="a">+</span>
      <span class="n">Stage 2 · TF-IDF + LR<br><small>transcript risk (optional)</small></span><span class="a">→</span>
      <span class="n">PostgreSQL</span><span class="a">→</span>
      <span class="n">Dashboard · History · Reports</span></div>""", unsafe_allow_html=True)
    st.write("")
    a, b = st.columns(2, gap="large")
    with a:
        ui.card("Technology", "")
        ui.kv_table([("Interface", "Streamlit + custom CSS"), ("Database", "PostgreSQL via SQLAlchemy 2 / psycopg 3"),
                     ("Models", "scikit-learn pipelines (joblib), supplied unchanged"),
                     ("Audio", "librosa, soundfile, NumPy"), ("Charts", "Plotly"),
                     ("Reports", "JSON · CSV · PDF (ReportLab)"), ("Tests", "pytest"),
                     ("Optional API", "FastAPI (api/main.py) sharing the same pipeline")])
    with b:
        ui.card("Team configuration", "")
        info = team_info()
        ui.kv_table([(k, v or "Not configured — set in .env") for k, v in info.items()])
        st.caption("Set PROJECT_TEAM, PROJECT_GUIDE, PROJECT_INSTITUTION in `.env` to show your details here.")
    st.markdown("#### Responsible-AI limitations")
    for t in [
        "The two models give **separate** estimates. AI-generated voice ≠ phishing; human-like voice ≠ legitimate.",
        "Both models were trained on controlled datasets with **source and generator confounds**; high test scores "
        "do not equal verified real-world performance.",
        "Stage 2 was trained on **synthetic (gTTS) Hindi data**. It is experimental and not validated for real banking calls.",
        "Probabilities are model estimates and may be **uncalibrated**; they are not confidence guarantees.",
        "Speech-to-text (Faster-Whisper) can create the transcript if none is supplied; it is never fabricated, and ASR errors are shown.",
        "Do not use these prototype scores as the sole basis for financial, legal or security decisions.",
        "Uploaded audio is deleted after analysis by default; transcripts are stored unless turned off in Settings.",
    ]:
        st.markdown(f"- {t}")

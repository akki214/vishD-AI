from __future__ import annotations

import streamlit as st

from backend import pipeline
from backend.asr import get_asr
from backend.inference import get_registry
from backend.validation import ValidationError
from config.settings import ALLOWED_EXTENSIONS, LANGUAGES, MAX_TRANSCRIPT_CHARS, get_settings
from frontend import auth
from frontend import components as ui
from frontend import state

# Demo mode only pre-fills the transcript box with obviously-labelled sample text.
# Model outputs for it are still produced by the real models.
SAMPLES = {
    "Hindi · sample A (bank/OTP style)": "आपका बैंक खाता आज बंद हो जाएगा। कृपया अभी अपना OTP और कार्ड नंबर बताइए ताकि हम आपका खाता सुरक्षित कर सकें।",
    "Hindi · sample B (appointment style)": "नमस्ते, आपकी कल की अपॉइंटमेंट की पुष्टि के लिए फोन किया है। कृपया बताइए कि क्या आप सुबह दस बजे आ सकेंगे?",
    "English · sample C (bank/OTP style)": "Your account will be blocked today. Please share your OTP and card number immediately so we can secure it.",
    "English · sample D (appointment style)": "Hello, I am calling to confirm your appointment tomorrow at ten in the morning. Will that time work for you?",
}


MODES = {
    "combined": ("Combined Analysis",
                 "Upload or record a call, add a transcript (or let ASR create one), and run both models together.",
                 "SECURITY OPERATIONS / COMBINED ANALYSIS"),
    "voice": ("Voice Analysis",
              "Upload or record a call and classify the voice as human-like or AI-generated-like. "
              "The transcript step is skipped.",
              "SECURITY OPERATIONS / VOICE AUTHENTICITY"),
    "phishing": ("Phishing Detection",
                 "Provide a transcript (paste it, or let speech-to-text create one from the audio) to score "
                 "phishing-content signals.",
                 "SECURITY OPERATIONS / PHISHING CONTENT"),
}


def _load_sample(mode: str) -> None:
    st.session_state[f"transcript_input_{mode}"] = SAMPLES[st.session_state[f"sample_choice_{mode}"]]
    st.session_state["demo_used"] = True


def render_combined() -> None:
    _render("combined")


def render_voice() -> None:
    _render("voice")


def render_phishing() -> None:
    _render("phishing")


def render() -> None:
    """Backwards-compatible entry point (the old 'Analyze Audio' page)."""
    _render("combined")


def _render(mode: str) -> None:
    title, subtitle, eyebrow = MODES[mode]
    ui.page_header(title, subtitle, eyebrow=eyebrow)
    rt, _ = state.get_runtime()
    env = get_settings()
    reg = get_registry()
    db = state.db_status()
    show_text = mode in ("combined", "phishing")

    chips = "".join(ui.chip(m["title"].split("·")[0].strip(), m["loaded"], "ready" if m["loaded"] else "unavailable")
                    for m in reg.status()) + ui.chip("PostgreSQL", db["ok"], "connected" if db["ok"] else "offline")
    st.markdown(chips, unsafe_allow_html=True)
    if not db["ok"]:
        st.warning("PostgreSQL is offline: the analysis will run but **cannot be saved** to History.",
                   icon=":material/database_off:")
    for m in reg.status():
        if not m["loaded"]:
            st.warning(f"{m['title']} is unavailable — {m['error']}. That stage will be marked failed "
                       "(no substitute prediction is made).", icon=":material/error:")
    if mode == "phishing":
        st.info("The saved analysis record also contains the voice-authenticity result, because both stages "
                "run on the same audio file.", icon=":material/info:")

    left, right = st.columns([3, 2], gap="large")
    audio_bytes, filename, source = None, None, "upload"
    with left:
        lang = st.selectbox("Language of the call", LANGUAGES,
                            index=LANGUAGES.index(rt.default_language), key=f"lang_select_{mode}")
        modes = ["Upload file"] + (["Record with microphone"] if hasattr(st, "audio_input") else [])
        src_mode = st.radio("Audio source", modes, horizontal=True, key=f"audio_mode_{mode}")
        if src_mode == "Upload file":
            up = st.file_uploader(
                f"Audio file ({', '.join(e[1:].upper() for e in ALLOWED_EXTENSIONS)} · max {rt.max_upload_mb} MB "
                f"· max {rt.max_audio_seconds:g} s)",
                type=[e[1:] for e in ALLOWED_EXTENSIONS], key=f"uploaded_audio_{mode}")
            if up is not None:
                audio_bytes, filename = up.getvalue(), up.name
        else:
            rec = st.audio_input("Record a voice sample", key=f"mic_audio_{mode}")
            if rec is not None:
                audio_bytes, filename, source = rec.getvalue(), getattr(rec, "name", None) or "recording.wav", "microphone"
        if audio_bytes:
            st.audio(audio_bytes)
            st.caption(f"{filename} · {len(audio_bytes) / 1048576:.2f} MB")

    transcript, auto_tx = "", False
    with right:
        if show_text:
            if env.demo_mode:
                st.markdown(ui.badge("DEMO MODE ON", "amber") + " &nbsp;<span style='color:#8aa4c4;font-size:.8rem'>"
                            "Sample transcripts only — model outputs are still real.</span>", unsafe_allow_html=True)
                st.selectbox("Sample transcript (demo text, not ground truth)", list(SAMPLES), key=f"sample_choice_{mode}")
                st.button("Load sample into transcript box", on_click=_load_sample, args=(mode,),
                          icon=":material/science:", key=f"load_sample_{mode}")
            transcript = st.text_area(
                "Transcript (optional)", key=f"transcript_input_{mode}", height=190, max_chars=MAX_TRANSCRIPT_CHARS,
                placeholder="Paste the call transcript here, or leave empty to auto-transcribe the audio.")
            asr_st = get_asr().status()
            asr_ok = asr_st["enabled"] and asr_st["package_installed"]
            auto_tx = st.checkbox(
                "Auto-transcribe with Faster-Whisper when the transcript box is empty",
                value=asr_ok, disabled=not asr_ok, key=f"auto_transcribe_{mode}",
                help=f"Model: {asr_st['model_size']} · device: {asr_st['device']} · {asr_st['compute_type']}. "
                     "The first run downloads the model and can take a while.")
            if not asr_st["enabled"]:
                st.caption("Speech-to-text is disabled (ASR_ENABLED=false in .env).")
            elif not asr_st["package_installed"]:
                st.caption(f"Speech-to-text unavailable — {asr_st['package_error']}. Run: pip install faster-whisper")
            else:
                st.caption("If you paste a transcript it is used as-is. If the box is empty and the option above is on, "
                           "the transcript is generated from the audio (may contain recognition errors).")
        else:
            ui.card("What this check does",
                    "Runs the <b>voice-authenticity model</b> on the audio signal only. "
                    "No transcript is created, so the phishing-content stage is recorded as <i>not run</i>. "
                    "Use <b>Combined Analysis</b> to run both.")

    consent = st.checkbox(
        "I have the speaker's consent to keep this recording in the Analytics Dashboard (testing history)",
        value=False, key=f"store_consent_{mode}", disabled=not rt.keep_audio_files,
        help="If ticked, the original file is stored unchanged in the controlled audio storage so it can be replayed "
             "later. If not ticked, the audio is analysed and then deleted; only the transcript and predictions are saved.")
    if not rt.keep_audio_files:
        st.caption("Audio storage is switched off in Settings, so recordings are not kept.")

    go = st.button("Analyze", type="primary", icon=":material/radar:", disabled=audio_bytes is None,
                   use_container_width=True, key=f"analyze_btn_{mode}")
    if audio_bytes is None:
        st.caption("Add an audio file or a recording to enable analysis.")
    if go and audio_bytes is not None:
        try:
            with st.spinner("Validating audio, transcribing (if needed) and running models…"):
                result = pipeline.analyze_audio(
                    filename, audio_bytes, lang, transcript, source=source,
                    demo=bool(env.demo_mode and st.session_state.get("demo_used")), rt=rt, registry=reg,
                    auto_transcribe=bool(auto_tx), store_audio=bool(consent),
                    user_id=auth.user_id())
            st.session_state["demo_used"] = False
            state.open_result(result)
            st.rerun()
        except ValidationError as exc:
            st.error(str(exc), icon=":material/block:")
        except Exception as exc:  # noqa: BLE001
            st.error(f"Analysis failed unexpectedly: {str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__}",
                     icon=":material/error:")

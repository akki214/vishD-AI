from __future__ import annotations

import json

import streamlit as st

from backend.asr import get_asr
from backend.inference import get_registry
from backend.utils import fmt_bytes
from config.settings import get_settings
from frontend import components as ui
from frontend import state

SUPPLIED_FILES = [
    "vishguard_authenticity.py", "vishguard_authenticity_svm.joblib", "vishguard_authenticity_config.json",
    "vishguard_stage2.py", "vishguard_stage2_text_baseline_v3.joblib", "vishguard_stage2_config_v3.json",
    "vishguard_integrated.py", "vishguard_integrated_config.json",
]


def render() -> None:
    ui.page_header("Model Center", "Artifact availability, load status and limitations of the supplied models.")
    reg = get_registry()
    if st.button("Reload models", icon=":material/refresh:"):
        reg.reload()
        st.toast("Models reloaded")
    for m in reg.status():
        st.markdown(f"### {m['title']}")
        chips = (ui.chip("Module file", m["module_exists"], m["module_file"])
                 + ui.chip("Model artifact", m["model_exists"], f"{m['model_file']} · {fmt_bytes(m['model_size_bytes'])}")
                 + ui.chip("Loaded", m["loaded"], "ready" if m["loaded"] else "failed"))
        st.markdown(chips, unsafe_allow_html=True)
        if m["error"]:
            st.error(f"Load error — {m['error']}", icon=":material/error:")
        for n in m["notes"]:
            st.warning(n, icon=":material/info:")
        a, b = st.columns(2)
        with a:
            ui.card("Task & pipeline", "")
            ui.kv_table([("Task", m["task"]), ("Pipeline", m["pipeline"] or "— (not loaded)"),
                         ("Artifact SHA-256 (first 16)", m["sha256_short"] or "—"),
                         ("Class labels", ", ".join(f"{k} = {v}" for k, v in m["labels"].items()))])
            st.caption(m["training_note"])
        with b:
            ui.card("Limitations", "")
            for lim in m["limitations"]:
                st.markdown(f"- {lim}")
        st.divider()

    st.markdown("### Speech-to-text · Faster-Whisper")
    a_st = get_asr().status()
    st.markdown(ui.chip("Enabled", a_st["enabled"], "yes" if a_st["enabled"] else "ASR_ENABLED=false")
                + ui.chip("faster-whisper package", a_st["package_installed"],
                          "installed" if a_st["package_installed"] else "not installed")
                + ui.chip("Model loaded", a_st["loaded"], "ready" if a_st["loaded"] else "loads on first use"),
                unsafe_allow_html=True)
    if a_st["package_error"]:
        st.error(f"{a_st['package_error']} — run: pip install faster-whisper", icon=":material/error:")
    if a_st["load_error"]:
        st.error(f"Load error — {a_st['load_error']}", icon=":material/error:")
    ui.kv_table([("Model size", a_st["model_size"]), ("Device", a_st["device"]),
                 ("Compute type", a_st["compute_type"]), ("Language hint", "hi for Hindi, auto for Other")])
    st.caption("Used only when the transcript box is empty. The first run downloads the Whisper model "
               "(internet needed once). Transcripts can contain recognition errors.")
    st.divider()

    with st.expander("Supplied integration package — file check"):
        d = get_settings().models_dir
        ui.kv_table([(f, "present" if (d / f).is_file() else "MISSING") for f in SUPPLIED_FILES])
    with st.expander("Supplied configuration files (as delivered)"):
        for f in ("vishguard_authenticity_config.json", "vishguard_stage2_config_v3.json"):
            p = get_settings().models_dir / f
            if p.is_file():
                st.caption(f)
                st.json(json.loads(p.read_text(encoding="utf-8")))
        st.caption("Note: absolute paths inside these files refer to the original Google Colab/Drive layout; "
                   "VISHGUARD AI loads the artifacts from its own `models/` folder instead.")

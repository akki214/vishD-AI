from __future__ import annotations

from dataclasses import replace

import streamlit as st

from backend import maintenance, runtime_settings
from config.settings import LANGUAGES, get_settings
from frontend import components as ui
from frontend import state


def render() -> None:
    ui.page_header("Settings", "Stored in PostgreSQL (table app_settings) and applied immediately.")
    rt, err = state.get_runtime()
    db = state.db_status()
    if err or not db["ok"]:
        st.warning("PostgreSQL is offline, so changes cannot be saved. Showing defaults from `.env`.",
                   icon=":material/database_off:")

    with st.form("settings_form"):
        a, b = st.columns(2, gap="large")
        with a:
            st.markdown("**Analysis**")
            lang = st.selectbox("Default language", LANGUAGES, index=LANGUAGES.index(rt.default_language))
            mb = st.number_input("Max upload size (MB)", 1, 200, int(rt.max_upload_mb))
            mx = st.number_input("Max audio duration (seconds)", 1.0, 3600.0, float(rt.max_audio_seconds), step=10.0)
            mn = st.number_input("Min audio duration (seconds)", 0.1, 60.0, float(rt.min_audio_seconds), step=0.1)
        with b:
            st.markdown("**Privacy & retention**")
            keep = st.toggle("Keep uploaded audio files on disk", rt.keep_audio_files)
            store_tx = st.toggle("Store transcripts in the database", rt.store_transcripts)
            a_days = st.number_input("Delete stored audio older than (days, 0 = never)", 0, 3650, int(rt.audio_retention_days))
            r_days = st.number_input("Delete whole records older than (days, 0 = keep forever)", 0, 3650, int(rt.record_retention_days))
            st.markdown("**Interface**")
            rows = st.selectbox("History rows per page", [10, 25, 50, 100], index=[10, 25, 50, 100].index(rt.rows_per_page))
            raw = st.toggle("Show raw JSON on result pages", rt.show_raw_json)
        saved = st.form_submit_button("Save settings", type="primary", icon=":material/save:")
    if saved:
        new = replace(rt, default_language=lang, max_upload_mb=int(mb), max_audio_seconds=float(mx),
                      min_audio_seconds=float(mn), keep_audio_files=keep, store_transcripts=store_tx,
                      audio_retention_days=int(a_days), record_retention_days=int(r_days),
                      rows_per_page=int(rows), show_raw_json=raw)
        _, e = state.safe_db(runtime_settings.save, new)
        if e:
            st.error(f"Could not save: {e}")
        else:
            state.refresh_runtime()
            st.success("Settings saved.")
            st.rerun()

    st.markdown("#### Retention clean-up")
    st.caption("Applies the retention values above to existing data. Deleted records cannot be recovered.")
    ok = st.checkbox("I understand that matching audio files / records will be deleted")
    if st.button("Run clean-up now", disabled=not ok, icon=":material/cleaning_services:"):
        res, e = state.safe_db(maintenance.run_retention, rt)
        st.error(e) if e else st.success(f"Removed {res['audio_files_removed']} stored audio file(s); "
                                         f"deleted {res['records_deleted']} record(s).")

    st.markdown("#### Environment (read-only, from `.env`)")
    env = get_settings()
    ui.kv_table([("Demo mode", "ON (labelled)" if env.demo_mode else "off (default)"),
                 ("Upload folder", str(env.upload_dir)), ("Models folder", str(env.models_dir)),
                 ("Time zone", env.timezone)])

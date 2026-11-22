"""Analytics Dashboard · Testing History (rows with audio players, filters, detail view)."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from html import escape

import streamlit as st

from backend import analytics_reports, audio_store, history_service
from backend.utils import fmt_bytes, fmt_dt, local_tz, pct
from config.settings import PHISHING_LABELS, VOICE_LABELS
from database import analytics_repository as repo
from database import repository as legacy
from frontend import auth, state
from frontend import components as ui
from frontend import theme

SOURCE_LABEL = {"asr": "ASR-generated", "manual": "Manually supplied", "none": "None"}
MAX_INLINE_AUDIO_BYTES = 15 * 1024 * 1024
SORTS = {"Newest first": ("timestamp", True), "Oldest first": ("timestamp", False),
         "Slowest first": ("processing_time", True), "Fastest first": ("processing_time", False)}


def day_bounds(rng) -> tuple[datetime | None, datetime | None]:
    if isinstance(rng, (tuple, list)) and len(rng) == 2:
        tz = local_tz()
        return (datetime.combine(rng[0], time.min, tzinfo=tz),
                datetime.combine(rng[1] + timedelta(days=1), time.min, tzinfo=tz))
    return None, None


def _filters() -> dict:
    with st.expander("Search & filters", expanded=True):
        search = st.text_input("Search (test ID, file name or transcript)", key="ah_search")
        c = st.columns(3)
        voice = c[0].multiselect("Voice prediction", list(VOICE_LABELS), key="ah_voice",
                                 format_func=lambda v: ui.VOICE_BADGE[v][0])
        phishing = c[1].multiselect("Phishing classification", list(PHISHING_LABELS) + ["not_run"],
                                    key="ah_phish", format_func=lambda v: "Not run" if v == "not_run"
                                    else ui.PHISH_BADGE[v][0])
        status = c[2].multiselect("Execution status", ["success", "partial", "failed"], key="ah_status")
        d_from = d_to = None
        if st.checkbox("Filter by date range", key="ah_use_dates"):
            today = datetime.now(local_tz()).date()
            d_from, d_to = day_bounds(st.date_input("Date range", (today - timedelta(days=30), today), key="ah_dates"))
        s = st.columns([1, 1, 2])
        sort = s[0].selectbox("Sort", list(SORTS), key="ah_sort")
        per = s[1].selectbox("Rows per page", [5, 10, 20], index=1, key="ah_per")
    return {"search": search or None, "voice": voice, "phishing": phishing, "statuses": status,
            "date_from": d_from, "date_to": d_to, "_sort": SORTS[sort], "_per": per}


def _open(test_id: str) -> None:
    st.session_state["an_selected"] = test_id


def _close() -> None:
    st.session_state["an_selected"] = None


def _player(row: dict, key: str, inline: bool = True) -> None:
    sstate = history_service.audio_state(row)
    if sstate != "retained":
        msg = {"missing": "⚠ audio file missing on disk", "deleted": "audio deleted",
               "not_retained": "audio not retained (no consent / storage off)"}[sstate]
        st.markdown(f'<div class="vg-sub">{msg}</div>', unsafe_allow_html=True)
        return
    if inline and (row.get("audio_size") or 0) > MAX_INLINE_AUDIO_BYTES:
        st.markdown('<div class="vg-sub">large file - open the record to play</div>', unsafe_allow_html=True)
        return
    try:
        data = audio_store.read_bytes(row["audio_storage_key"])
        st.audio(data, format=audio_store.content_type(row.get("audio_format") or "wav"))
    except audio_store.AudioStoreError as exc:
        st.caption(f"Audio unavailable: {exc}")


def _secs(v) -> str:
    return "—" if v is None else "%.2f s" % v


def _prob(label, p):
    return "" if p is None else f'<div class="vg-sub">{pct(p)} · model estimate</div>'


def _table(rows: list[dict]) -> None:
    widths = [1.4, 2.5, 2.1, 1.5, 1.6, 0.8, 1.1, 0.9]
    heads = ["Test", "Audio", "Transcript", "Voice", "Transcript class", "Time", "Status", ""]
    for col, h in zip(st.columns(widths), heads):
        col.markdown(f'<div class="vg-th">{h}</div>', unsafe_allow_html=True)
    for r in rows:
        st.markdown('<div class="vg-rowline"></div>', unsafe_allow_html=True)
        c = st.columns(widths)
        c[0].markdown(f'<div class="vg-mono">{escape(r["test_id"])}</div>'
                      f'<div class="vg-sub">{fmt_dt(r["timestamp"], False)}</div>', unsafe_allow_html=True)
        with c[1]:
            st.markdown(f'<div class="vg-tx">{escape(r.get("audio_filename") or "—")}</div>', unsafe_allow_html=True)
            _player(r, r["test_id"])
        tx = (r.get("transcript") or "").strip()
        c[2].markdown(f'<div class="vg-tx">{escape(tx[:110] + ("…" if len(tx) > 110 else "")) or "—"}</div>'
                      f'<div class="vg-sub">source: {r["transcript_source"]}</div>', unsafe_allow_html=True)
        c[3].markdown(ui.voice_badge(r.get("voice_prediction")) + _prob("", r.get("voice_probability")),
                      unsafe_allow_html=True)
        c[4].markdown(ui.phishing_badge(r.get("phishing_prediction"), r.get("phishing_status"))
                      + _prob("", r.get("phishing_probability")), unsafe_allow_html=True)
        c[5].markdown(f'<div class="vg-tx">{_secs(r.get("processing_time"))}</div>', unsafe_allow_html=True)
        c[6].markdown(ui.status_badge(r["execution_status"]), unsafe_allow_html=True)
        c[7].button("Open", key=f"open_{r['test_id']}", on_click=_open, args=(r["test_id"],),
                    use_container_width=True)


def _stage_cards(r: dict) -> None:
    a, b = st.columns(2)
    with a:
        if r.get("voice_status") == "completed":
            ai = r["voice_prediction"] == "AI-generated"
            inner = (ui.voice_badge(r["voice_prediction"]) + f'<div class="vg-verdict">{ui.VOICE_BADGE[r["voice_prediction"]][0]}</div>'
                     + ui.prob_bar("P(human) · model estimate", 1 - r["voice_prob_ai"], theme.CYAN)
                     + ui.prob_bar("P(AI-generated) · model estimate", r["voice_prob_ai"], theme.VIOLET)
                     + f'<div class="vg-note">Model: {escape(r.get("voice_model_version") or "—")}</div>')
        else:
            inner = ui.badge("No prediction", "rose") + '<div class="vg-verdict">Stage 1 did not complete</div>'
        ui.card("Stage 1 · Voice authenticity", inner)
    with b:
        if r.get("phishing_status") == "completed":
            p = r["phishing_prob_phishing"]
            inner = (ui.phishing_badge(r["phishing_prediction"]) + f'<div class="vg-verdict">{ui.PHISH_BADGE[r["phishing_prediction"]][0]}</div>'
                     + ui.prob_bar("P(phishing-like) · model estimate", p, theme.ROSE)
                     + ui.prob_bar("P(legitimate-like) · model estimate", 1 - p, theme.TEAL)
                     + f'<div class="vg-note">Model: {escape(r.get("phishing_model_version") or "—")}</div>')
        else:
            inner = ui.badge("Not run", "grey") + '<div class="vg-verdict">Transcript stage did not run</div>'
        ui.card("Stage 2 · Transcript phishing risk", inner)
    st.caption("Two independent model estimates. Probabilities are uncalibrated; neither result proves fraud or legitimacy.")


def _detail(test_id: str) -> None:
    uid = auth.scope_user_id()
    r = repo.get_history(test_id, uid)
    if not r:
        st.warning("This record no longer exists.")
        _close()
        return
    with st.container(border=True):
        h = st.columns([4, 1])
        h[0].markdown(f'<div class="vg-pagehead"><h1 style="font-size:1.3rem">Test <code>{escape(test_id)}</code></h1></div>',
                      unsafe_allow_html=True)
        h[1].button("Close", icon=":material/close:", on_click=_close, use_container_width=True)
        st.markdown(ui.status_badge(r["execution_status"]) + " " + ui.badge(r["interface"].upper(), "grey")
                    + (" " + ui.badge("DEMO", "amber") if r["demo_mode"] else ""), unsafe_allow_html=True)
        st.caption(f"{fmt_dt(r['timestamp'])} · processed in {_secs(r['processing_time'])}")
        if r["error_message"]:
            st.error(f"{', '.join(r['error_categories']) or 'error'}: {r['error_message']}", icon=":material/error:")
        _stage_cards(r)
        left, right = st.columns([3, 2], gap="large")
        with left:
            st.markdown("**Original recording**")
            _player(r, f"d_{test_id}", inline=False)
            st.markdown("**Transcript used for Stage 2**")
            st.markdown(ui.badge(SOURCE_LABEL[r["transcript_source"]], "amber" if r["transcript_source"] == "asr" else "grey"), unsafe_allow_html=True)
            if r["transcript"]:
                st.text_area("Transcript", r["transcript"], height=130, disabled=True,
                             key=f"d_tx_{test_id}", label_visibility="collapsed")
            else:
                st.caption("No transcript stored for this test.")
        with right:
            st.markdown("**Audio metadata**")
            ui.kv_table([("File name", r.get("audio_filename") or "—"), ("Format", (r.get("audio_format") or "—").upper()),
                         ("Size", fmt_bytes(r.get("audio_size"))),
                         ("Duration", "—" if r.get("duration_seconds") is None else f"{r['duration_seconds']:.2f} s"),
                         ("Uploaded", fmt_dt(r["timestamp"])), ("Language selected", r.get("language") or "—"),
                         ("Storage", history_service.audio_state(r).replace("_", " ")),
                         ("Storage consent", "given" if r["consent_to_store"] else "not given"),
                         ("SHA-256", (r.get("audio_sha256") or "—")[:24] + ("…" if r.get("audio_sha256") else ""))])
        if r["warnings"]:
            with st.expander(f"Warnings ({len(r['warnings'])})"):
                for w in r["warnings"]:
                    st.markdown(f"- {w}")

        act = st.columns(4)
        if r.get("audio_storage_key"):
            if act[0].button("Verify audio integrity", icon=":material/verified:", key=f"ver_{test_id}"):
                try:
                    v = history_service.verify_audio(test_id, uid)
                    (st.success if v["ok"] else st.error)(
                        "Recording is byte-for-byte identical to the upload." if v["ok"]
                        else "Stored file differs from the original upload!")
                except audio_store.AudioStoreError as exc:
                    st.error(str(exc))
        if legacy.get_analysis(test_id, uid):
            act[1].button("Full analysis report", icon=":material/open_in_new:", key=f"full_{test_id}",
                          on_click=lambda: state.open_result(legacy.get_analysis(test_id, uid)))
        if not auth.is_admin():
            st.caption("Downloading, deleting and labelling records needs an administrator account.")
            return
        if history_service.audio_state(r) == "retained":
            try:
                data, ctype, name = history_service.load_audio(test_id, uid)
                act[2].download_button("Download audio", data, name, ctype, icon=":material/download:",
                                       key=f"dl_{test_id}")
            except audio_store.AudioStoreError as exc:
                st.error(str(exc))
        _ground_truth(r)
        with st.expander("Delete"):
            ok = st.checkbox("I understand this is permanent", key=f"delok_{test_id}")
            c = st.columns(2)
            if r.get("audio_storage_key") and c[0].button("Delete audio only", disabled=not ok, key=f"dela_{test_id}",
                                                         icon=":material/audio_file:"):
                history_service.delete_audio(test_id, uid)
                st.toast("Audio securely deleted")
                st.rerun()
            if c[1].button("Delete record + audio", disabled=not ok, key=f"delr_{test_id}", icon=":material/delete:"):
                history_service.delete_test(test_id, uid)
                _close()
                st.toast("Record and audio deleted")
                st.rerun()


def _ground_truth(r: dict) -> None:
    with st.expander("Verified ground truth (optional)"):
        st.caption("Only set a label if you KNOW the truth (e.g. you recorded or generated the sample). "
                   "Unlabelled tests are never scored as correct or incorrect.")
        opts_v, opts_p = ["unknown"] + list(VOICE_LABELS), ["unknown"] + list(PHISHING_LABELS)
        with st.form(f"gt_{r['test_id']}"):
            v = st.selectbox("True voice type", opts_v, index=opts_v.index(r.get("true_voice_label") or "unknown"))
            p = st.selectbox("True transcript class", opts_p,
                             index=opts_p.index(r.get("true_phishing_label") or "unknown"))
            note = st.text_input("Source of this label", r.get("ground_truth_note") or "", max_chars=500)
            if st.form_submit_button("Save labels"):
                history_service.set_ground_truth(r["test_id"], None if v == "unknown" else v,
                                                 None if p == "unknown" else p, note, auth.scope_user_id())
                st.toast("Ground truth saved")
                st.rerun()


def render(db: dict) -> None:
    sel = st.session_state.get("an_selected")
    if sel:
        _detail(sel)
    chosen = _filters()
    sort, per = chosen.pop("_sort"), chosen.pop("_per")
    f = auth.scoped(chosen)  # normal users: only their own test runs
    total, err = state.safe_db(repo.count_history, f, default=0)
    if err:
        st.error(err)
        return
    if total == 0:
        ui.empty_state("No matching tests", "Run an analysis on the Combined Analysis page (tick the storage-consent box "
                       "to keep the recording)." if not any(chosen.values()) else "Nothing matches these filters.")
        return
    pages = max(1, -(-total // per))
    if st.session_state.get("ah_page", 1) > pages:
        st.session_state["ah_page"] = 1
    top = st.columns([3, 1])
    top[0].markdown(f"**{total:,}** test{'s' if total != 1 else ''}")
    page = top[1].number_input("Page", 1, pages, 1, key="ah_page")
    rows, err = state.safe_db(repo.list_history, f, per, (page - 1) * per, sort[0], sort[1], default=[])
    if err:
        st.error(err)
        return
    _table(rows)
    st.divider()
    e = st.columns([1, 1, 3])
    if e[0].button("Prepare CSV export", icon=":material/table:", key="ah_prep"):
        data, err = state.safe_db(repo.export_rows, f, default=[])
        st.session_state["an_csv"] = None if err else analytics_reports.history_csv(data)
    if st.session_state.get("an_csv"):
        e[1].download_button("Download CSV", st.session_state["an_csv"],
                             f"vishguard_history_{datetime.now():%Y%m%d_%H%M%S}.csv", "text/csv",
                             icon=":material/download:", type="primary", key="ah_dl")

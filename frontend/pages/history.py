from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from backend import reports
from backend.utils import fmt_dt, local_tz
from config.settings import LANGUAGES
from backend import history_service
from database import repository
from frontend import auth
from frontend import components as ui
from frontend import result_view, state

STATUSES = ["completed", "partial", "failed"]


def _filters() -> dict:
    with st.expander("Search & filters", expanded=True):
        search = st.text_input("Search (analysis ID, file name or transcript text)", key="h_search")
        c = st.columns(4)
        langs_db, _ = state.safe_db(repository.distinct_languages, default=[], user_id=auth.scope_user_id())
        languages = c[0].multiselect("Language", sorted(set(LANGUAGES) | set(langs_db or [])), key="h_lang")
        stage1 = c[1].multiselect("Voice prediction", ["human", "AI-generated"], key="h_s1")
        stage2 = c[2].multiselect("Transcript risk", ["phishing_like", "legitimate_like", "not_run"], key="h_s2")
        statuses = c[3].multiselect("Status", STATUSES, key="h_status")
        use_dates = st.checkbox("Filter by date range", key="h_use_dates")
        d_from = d_to = None
        if use_dates:
            today = datetime.now(local_tz()).date()
            rng = st.date_input("Date range", (today - timedelta(days=30), today), key="h_dates")
            if isinstance(rng, (tuple, list)) and len(rng) == 2:
                tz = local_tz()
                d_from = datetime.combine(rng[0], time.min, tzinfo=tz)
                d_to = datetime.combine(rng[1] + timedelta(days=1), time.min, tzinfo=tz)
    return {"search": search or None, "languages": languages, "stage1": stage1, "stage2": stage2,
            "statuses": statuses, "date_from": d_from, "date_to": d_to}


def render() -> None:
    ui.page_header("History", "Every analysis saved in PostgreSQL. Search, filter, inspect and export.")
    rt, _ = state.get_runtime()
    db = state.db_status()
    if not db["ok"]:
        ui.db_error_state(db["error"])
        return
    if not db["schema_ready"]:
        st.warning("Tables are missing. Open System Status → Initialise schema.")
        return

    chosen_filters = _filters()
    filters = auth.scoped(chosen_filters)  # normal users: only their own analyses
    total, err = state.safe_db(repository.count_analyses, filters, default=0)
    if err:
        st.error(err)
        return
    if total == 0:
        ui.empty_state("No matching records",
                       "The database has no analyses yet." if not any(chosen_filters.values())
                       else "Nothing matches these filters. Try clearing some.")
        return

    per = rt.rows_per_page
    pages = max(1, -(-total // per))
    top = st.columns([2, 1, 1])
    top[0].markdown(f"**{total:,}** record{'s' if total != 1 else ''} · page size {per}")
    if st.session_state.get("h_page", 1) > pages:
        st.session_state["h_page"] = 1  # filters shrank the result set
    page = top[1].number_input("Page", 1, pages, 1, key="h_page")
    rows, err = state.safe_db(repository.list_analyses, filters, per, (page - 1) * per, default=[])
    if err:
        st.error(err)
        return

    table = pd.DataFrame([{
        "Analysis ID": r["analysis_id"], "Time": fmt_dt(r["created_at"], False), "File": r["original_filename"],
        "Duration (s)": round(r["duration_seconds"], 1), "Language": r["language"],
        "Voice": r["stage1_label"] or "—", "P(AI)": None if r["stage1_prob_ai"] is None else round(r["stage1_prob_ai"], 3),
        "Transcript risk": (r["stage2_label"] or "not run").replace("_", " "),
        "P(phishing-like)": None if r["stage2_prob_phishing"] is None else round(r["stage2_prob_phishing"], 3),
        "Status": r["status"], "Demo": r["demo_mode"],
    } for r in rows])
    sel = st.dataframe(table, hide_index=True, use_container_width=True, on_select="rerun",
                       selection_mode="single-row", key="h_table")

    # CSV export of ALL records matching the current filters (prepared on demand)
    e = st.columns([1, 1, 3])
    if e[0].button("Prepare CSV export", icon=":material/download:"):
        data, err = state.safe_db(repository.list_analyses, filters, 10000, 0, default=[])
        st.session_state["csv_export"] = None if err else reports.rows_csv(data)
        if err:
            st.error(err)
    if st.session_state.get("csv_export"):
        e[1].download_button("Download CSV", st.session_state["csv_export"],
                             f"vishguard_history_{datetime.now():%Y%m%d_%H%M%S}.csv", "text/csv",
                             icon=":material/table:", type="primary")

    st.divider()
    if not sel or not sel.selection.rows:
        st.caption("Select a row above to see full details.")
        return
    chosen = rows[sel.selection.rows[0]]
    full, err = state.safe_db(repository.get_analysis, chosen["analysis_id"], auth.scope_user_id())
    if err or not full:
        st.error(err or "Record no longer exists.")
        return
    result_view.render(full, show_raw_json=rt.show_raw_json, key=f"hist_{full['analysis_id']}")
    c = st.columns([1, 3])
    c[0].button("Open in Results", icon=":material/open_in_new:", on_click=state.open_result, args=(full,))
    with st.expander("Delete this record"):
        st.caption("Removes this analysis and its audio metadata permanently.")
        ok = st.checkbox("I understand this cannot be undone", key=f"del_ok_{full['analysis_id']}")
        if st.button("Delete record", disabled=not ok, icon=":material/delete:", key=f"del_{full['analysis_id']}"):
            # unified delete: prediction_history + legacy rows + secure removal of the stored recording
            _, derr = state.safe_db(history_service.delete_test, full["analysis_id"],
                                  auth.scope_user_id())
            if derr:
                st.error(derr)
            else:
                st.session_state["pdf_cache"].pop(full["analysis_id"], None)
                if (st.session_state.get("last_result") or {}).get("analysis_id") == full["analysis_id"]:
                    st.session_state["last_result"] = None
                st.toast("Record deleted", icon=":material/delete:")
                st.rerun()

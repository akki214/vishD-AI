from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from backend.inference import get_registry
from backend.utils import fmt_dt, local_tz
from database import repository
from frontend import auth
from frontend import components as ui
from frontend import state, theme


def render() -> None:
    ui.page_header("Voice Security Command Center",
                   "Monitor voice-origin signals, phishing-content signals and recent analysis activity.",
                   eyebrow="SECURITY OPERATIONS / OVERVIEW")
    ui.hero()
    q = st.columns(3)
    q[0].button("Combined Analysis", icon=":material/hub:", type="primary", on_click=state.goto,
                args=("Combined Analysis",), use_container_width=True, key="home_q_combined")
    q[1].button("Voice Analysis", icon=":material/graphic_eq:", on_click=state.goto,
                args=("Voice Analysis",), use_container_width=True, key="home_q_voice")
    q[2].button("Phishing Detection", icon=":material/phishing:", on_click=state.goto,
                args=("Phishing Detection",), use_container_width=True, key="home_q_phish")
    st.write("")

    db = state.db_status()
    models = get_registry().status()
    chips = ui.chip("PostgreSQL", db["ok"], db.get("server_version", "offline")[:22] if db["ok"] else "offline")
    for m in models:
        chips += ui.chip(m["title"].split("·")[0].strip(), m["loaded"], "ready" if m["loaded"] else "unavailable")
    st.markdown(chips, unsafe_allow_html=True)

    if not db["ok"]:
        ui.db_error_state(db["error"])
        c = st.columns(2)
        c[0].button("Combined Analysis", icon=":material/hub:", on_click=state.goto, args=("Combined Analysis",),
                    use_container_width=True)
        c[1].button("System Status", icon=":material/database:", on_click=state.goto, args=("System Status",),
                    use_container_width=True)
        return
    if not db["schema_ready"]:
        st.warning("Database is reachable but the tables are missing. Open **System Status** and click "
                   "*Initialise schema*, or run `python -m database.init_db`.", icon=":material/table_chart:")
        return

    uid = auth.scope_user_id()  # None for admins (system-wide), own id for normal users
    k, err = state.safe_db(repository.kpis, default={}, user_id=uid)
    if err:
        ui.db_error_state(err)
        return
    total = k["total"]
    cols = st.columns(5)
    with cols[0]:
        ui.kpi("Total scans", f"{total:,}", f"{k['last_24h']} in last 24h")
    with cols[1]:
        r = f"{k['ai_voice'] / k['stage1_done']:.0%}" if k["stage1_done"] else "—"
        ui.kpi("AI-generated voice", r, f"{k['ai_voice']} of {k['stage1_done']} Stage 1 scans", theme.VIOLET)
    with cols[2]:
        r = f"{k['phishing_like'] / k['stage2_done']:.0%}" if k["stage2_done"] else "—"
        ui.kpi("Phishing-like text", r, f"{k['phishing_like']} of {k['stage2_done']} transcripts", theme.ROSE)
    with cols[3]:
        ui.kpi("Avg processing", f"{k['avg_ms']:.0f} ms" if k["avg_ms"] else "—", "per analysis", theme.TEAL)
    with cols[4]:
        ui.kpi("Needs attention", f"{k['partial'] + k['failed']}", f"{k['partial']} partial · {k['failed']} failed",
               theme.AMBER)

    st.write("")
    if total == 0:
        ui.empty_state("No scans yet", "Your dashboard fills with real data as soon as you analyse a file.")
        st.button("Analyze your first audio file", icon=":material/graphic_eq:", type="primary",
                  on_click=state.goto, args=("Combined Analysis",))
        return

    df, _ = state.safe_db(repository.insights_frame, 2000, default=pd.DataFrame(), user_id=uid)
    left, right = st.columns([3, 2])
    with left:
        if df is not None and not df.empty:
            tz = local_tz()
            day = df["created_at"].dt.tz_convert(tz).dt.strftime("%Y-%m-%d")
            per_day = day.value_counts().sort_index().tail(14)
            fig = go.Figure(go.Bar(x=per_day.index, y=per_day.values, marker_color=theme.CYAN))
            fig.update_layout(title=dict(text="Scans per day (last 14 active days)",
                                         font=dict(size=13, color=theme.MUTED)))
            st.plotly_chart(ui.style_fig(fig, 300), use_container_width=True, key="home_perday")
    with right:
        s1 = df["stage1_label"].value_counts() if df is not None and not df.empty else pd.Series(dtype=int)
        labels = ["human", "AI-generated"]
        fig = ui.donut(labels, [int(s1.get(x, 0)) for x in labels], [theme.CYAN, theme.VIOLET],
                       "Stage 1 voice predictions")
        st.plotly_chart(fig, use_container_width=True, key="home_s1")

    st.markdown("#### Recent scans")
    recent, _ = state.safe_db(repository.recent_analyses, 8, default=[], user_id=uid)
    table = pd.DataFrame([{
        "ID": r["analysis_id"], "Time": fmt_dt(r["created_at"], False), "File": r["original_filename"],
        "Language": r["language"], "Voice": r["stage1_label"] or "—",
        "Transcript risk": (r["stage2_label"] or "not run").replace("_", " "), "Status": r["status"],
    } for r in recent])
    sel = st.dataframe(table, hide_index=True, use_container_width=True, on_select="rerun",
                       selection_mode="single-row", key="home_recent")
    if sel and sel.selection.rows:
        st.button("Open selected scan", icon=":material/open_in_new:", type="primary",
                  on_click=state.open_result, args=(repository.get_analysis(recent[sel.selection.rows[0]]["analysis_id"], uid),))

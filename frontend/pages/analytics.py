"""Analytics Dashboard - KPI cards, graphs, history, model evaluation, errors and reports."""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from backend import analytics_reports, analytics_service
from backend.utils import local_tz
from database import analytics_repository as repo
from frontend import auth, state
from frontend import components as ui
from frontend import theme
from frontend.pages import analytics_errors, analytics_history, analytics_models


def _period() -> tuple[dict, str]:
    c = st.columns([1, 2, 3])
    choice = c[0].selectbox("Period", ["All time", "Last 7 days", "Last 30 days", "Custom range"], key="an_period")
    today = datetime.now(local_tz()).date()
    rng = None
    if choice == "Last 7 days":
        rng = (today - timedelta(days=6), today)
    elif choice == "Last 30 days":
        rng = (today - timedelta(days=29), today)
    elif choice == "Custom range":
        rng = c[1].date_input("Dates", (today - timedelta(days=30), today), key="an_range")
    d_from, d_to = analytics_history.day_bounds(rng)
    f = {"date_from": d_from, "date_to": d_to}
    label = choice if rng is None or choice != "Custom range" else f"{rng[0]} → {rng[1]}"
    c[2].markdown("<div class='vg-sub' style='padding-top:1.9rem'>Live prediction statistics (what the models "
                  "predicted) - not accuracy. Accuracy lives under Model Evaluation.</div>", unsafe_allow_html=True)
    return f, label


def _kpis(o: dict) -> None:
    def n(v):
        return f"{v:,}"
    voice_n, text_n = o["human_voice"] + o["ai_voice"], o["legitimate"] + o["phishing"]
    avg = "n/a" if o["avg_processing_time"] is None else f"{o['avg_processing_time']:.2f} s"
    med = "" if o["median_processing_time"] is None else f"median {o['median_processing_time']:.2f} s · p95 {o['p95_processing_time']:.2f} s"
    rate = "" if o["success_rate"] is None else f"{o['success_rate']:.0%} of all runs"
    cards = [
        ("Total test runs", n(o["total"]), "all stored runs", theme.CYAN),
        ("Successful prediction runs", n(o["success"]), rate, theme.GREEN),
        ("Failed executions", n(o["failed"]), f"+ {o['partial']:,} partial run(s)", theme.ROSE),
        ("Human-like voice", n(o["human_voice"]), f"of {voice_n:,} voice predictions", theme.CYAN),
        ("AI-generated-like voice", n(o["ai_voice"]), f"of {voice_n:,} voice predictions", theme.VIOLET),
        ("Legitimate-like transcripts", n(o["legitimate"]), f"of {text_n:,} transcript predictions", theme.TEAL),
        ("Phishing-like transcripts", n(o["phishing"]), f"of {text_n:,} transcript predictions", theme.ROSE),
        ("Average processing time", avg, med, theme.AMBER),
    ]
    for row in (cards[:4], cards[4:]):
        for col, (label, value, sub, accent) in zip(st.columns(4), row):
            with col:
                ui.kpi(label, value, sub, accent)


def _charts(p: dict) -> None:
    c = st.columns(3)
    v, t, x = p["voice"], p["transcript"], p["execution"]
    with c[0]:
        st.plotly_chart(ui.donut(["Human-like", "AI-generated-like"], [v["human"], v["ai_generated"]],
                                 [theme.CYAN, theme.VIOLET], "Voice authenticity distribution"),
                        use_container_width=True, key="g_voice")
    with c[1]:
        st.plotly_chart(ui.donut(["Legitimate-like", "Phishing-like"], [t["legitimate_like"], t["phishing_like"]],
                                 [theme.TEAL, theme.ROSE], "Transcript classification"),
                        use_container_width=True, key="g_text")
        if t["not_run"]:
            st.caption(f"{t['not_run']:,} run(s) had no transcript prediction and are not shown.")
    with c[2]:
        st.plotly_chart(ui.donut(["Success", "Partial", "Failed"], [x["success"], x["partial"], x["failed"]],
                                 [theme.GREEN, theme.AMBER, theme.ROSE], "Successful vs failed executions"),
                        use_container_width=True, key="g_exec")

    st.markdown("##### Testing activity over time")
    unit = st.radio("Group by", ["Daily", "Weekly"], horizontal=True, key="an_unit", label_visibility="collapsed")
    rows = p["activity_daily" if unit == "Daily" else "activity_weekly"]
    if rows:
        df = pd.DataFrame(rows)
        fig = go.Figure()
        for col, name, color in (("success", "Success", theme.GREEN), ("partial", "Partial", theme.AMBER),
                                 ("failed", "Failed", theme.ROSE)):
            fig.add_trace(go.Bar(x=df["period"], y=df[col], name=name, marker_color=color))
        fig.update_layout(barmode="stack", title=dict(text=f"{unit} test runs" + (" (week starting)" if unit == "Weekly" else ""),
                                                      font=dict(size=13, color=theme.MUTED)))
        st.plotly_chart(ui.style_fig(fig, 320), use_container_width=True, key="g_activity")
    else:
        ui.empty_state("No activity yet", "Run an analysis to see activity here.")

    st.markdown("##### Processing-time analysis")
    pt = p["processing_time"]
    if pt["count"]:
        a, b = st.columns(2)
        h = pt["histogram"]
        mids = [(h["edges"][i] + h["edges"][i + 1]) / 2 for i in range(len(h["counts"]))]
        fig = go.Figure(go.Bar(x=mids, y=h["counts"], marker_color=theme.CYAN))
        fig.update_layout(title=dict(text="Distribution of processing time", font=dict(size=13, color=theme.MUTED)))
        fig.update_xaxes(title="seconds")
        fig.update_yaxes(title="runs")
        a.plotly_chart(ui.style_fig(fig, 300), use_container_width=True, key="g_pt_hist")
        df = pd.DataFrame([r for r in p["activity_daily"] if r["avg_processing_time"] is not None])
        if not df.empty:
            fig = go.Figure(go.Scatter(x=df["period"], y=df["avg_processing_time"].astype(float), mode="lines+markers",
                                       line=dict(color=theme.AMBER)))
            fig.update_layout(title=dict(text="Average processing time per day", font=dict(size=13, color=theme.MUTED)))
            fig.update_yaxes(title="seconds")
            b.plotly_chart(ui.style_fig(fig, 300), use_container_width=True, key="g_pt_trend")
        ui.kv_table([("Runs timed", f"{pt['count']:,}"), ("Average", f"{pt['average']:.2f} s"),
                     ("Median", f"{pt['median']:.2f} s"), ("95th percentile", f"{pt['p95']:.2f} s"),
                     ("Fastest / slowest", f"{pt['min']:.2f} s / {pt['max']:.2f} s")])
    else:
        ui.empty_state("No timing data", "Processing times appear after the first completed run.")


def _reports(db: dict) -> None:
    st.markdown("##### Date-based analytics report")
    today = datetime.now(local_tz()).date()
    rng = st.date_input("Report period", (today - timedelta(days=29), today), key="rp_range")
    if not (isinstance(rng, (tuple, list)) and len(rng) == 2):
        st.info("Pick a start and an end date.")
        return
    start, end = rng
    d_from, d_to = analytics_history.day_bounds(rng)
    flt = auth.scoped({"date_from": d_from, "date_to": d_to})
    ov, err = state.safe_db(analytics_service.overview, flt)
    if err:
        st.error(err)
        return
    ui.kv_table([("Total runs", f"{ov['total']:,}"), ("Successful", f"{ov['success']:,}"),
                 ("Partial", f"{ov['partial']:,}"), ("Failed", f"{ov['failed']:,}")])
    if st.button("Generate report files", type="primary", key="rp_go"):
        daily, _ = state.safe_db(repo.activity, flt, "day", default=[])
        err_data, _ = state.safe_db(analytics_service.errors, flt)
        st.session_state["rp_files"] = {
            "pdf": analytics_reports.period_pdf(start, end, ov, daily, err_data),
            "csv": analytics_reports.period_csv(start, end, ov, daily, err_data),
            "hist": analytics_reports.history_csv(repo.export_rows(flt)), "tag": f"{start}_{end}"}
    files = st.session_state.get("rp_files")
    if files:
        c = st.columns(3)
        c[0].download_button("Report (PDF)", files["pdf"], f"vishguard_report_{files['tag']}.pdf", "application/pdf",
                             icon=":material/picture_as_pdf:", key="rp_pdf")
        c[1].download_button("Summary (CSV)", files["csv"], f"vishguard_summary_{files['tag']}.csv", "text/csv",
                             icon=":material/table:", key="rp_csv")
        c[2].download_button("Testing history (CSV)", files["hist"], f"vishguard_history_{files['tag']}.csv", "text/csv",
                             icon=":material/download:", key="rp_hist")
        st.caption("Reports contain no audio. The PDF also omits transcripts; the history CSV includes them, "
                   "so treat it as personal data.")
    st.markdown("##### Model evaluation report")
    st.caption("Available on the Model Evaluation tab once verified results are imported.")


def render() -> None:
    ui.page_header("Analytics Dashboard", "Every stored test run: audio, transcript, both model predictions and "
                   "processing details - all read live from PostgreSQL.")
    db = state.db_status()
    if not db.get("ok"):
        ui.db_error_state(db.get("error"))
        return
    if not auth.is_admin():
        st.markdown('<div class="vg-banner">You are viewing your own test runs only. Administrators see '
                    'system-wide analytics.</div>', unsafe_allow_html=True)
    tabs = st.tabs(["Overview", "Testing History", "Model Evaluation", "Error Analysis", "Reports"])
    with tabs[0]:
        flt, label = _period()
        flt = auth.scoped(flt)
        o, err = state.safe_db(analytics_service.overview, flt)
        if err:
            st.error(err)
        elif o["total"] == 0:
            ui.empty_state("No test runs yet" if label == "All time" else f"No test runs in {label}",
                           "Open Combined Analysis, tick the consent box and run a test - this dashboard fills automatically.")
        else:
            _kpis(o)
            p, err = state.safe_db(analytics_service.predictions, flt)
            if err:
                st.error(err)
            else:
                _charts(p)
        st.session_state["an_flt"] = flt
    with tabs[1]:
        analytics_history.render(db)
    with tabs[2]:
        analytics_models.render(db)
    with tabs[3]:
        analytics_errors.render(db, st.session_state.get("an_flt") or {})
    with tabs[4]:
        _reports(db)

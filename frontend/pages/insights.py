from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from backend.utils import local_tz
from database import repository
from frontend import auth
from frontend import components as ui
from frontend import state, theme


def render() -> None:
    ui.page_header("Threat Insights", "Patterns across your saved analyses. Voice and transcript signals are independent.")
    db = state.db_status()
    if not db["ok"]:
        ui.db_error_state(db["error"])
        return
    df, err = state.safe_db(repository.insights_frame, 5000, default=pd.DataFrame(),
                           user_id=auth.scope_user_id())
    if err:
        st.error(err)
        return
    if df is None or df.empty:
        ui.empty_state("No data to analyse yet", "Insights are computed from saved results. Analyse a few files first.")
        return

    demo_n = int(df["demo_mode"].sum())
    if demo_n:
        if st.checkbox(f"Exclude {demo_n} demo-mode scan(s)", value=True, key="ins_nodemo"):
            df = df[~df["demo_mode"]]
        if df.empty:
            ui.empty_state("Only demo scans exist", "Untick the box above to include them.")
            return

    s1 = df[df["stage1_label"].notna()]
    s2 = df[df["stage2_label"].notna()]
    c = st.columns(4)
    with c[0]:
        ui.kpi("Scans analysed", f"{len(df):,}", f"{len(s1)} with Stage 1 · {len(s2)} with Stage 2")
    with c[1]:
        ui.kpi("Mean P(AI-generated)", f"{s1['stage1_prob_ai'].mean():.0%}" if len(s1) else "—", "model estimate", theme.VIOLET)
    with c[2]:
        ui.kpi("Mean P(phishing-like)", f"{s2['stage2_prob_phishing'].mean():.0%}" if len(s2) else "—", "model estimate", theme.ROSE)
    with c[3]:
        ui.kpi("Median processing", f"{df['processing_ms'].median():.0f} ms", "per analysis", theme.TEAL)
    st.write("")

    a, b = st.columns(2)
    with a:
        day = df["created_at"].dt.tz_convert(local_tz()).dt.strftime("%Y-%m-%d")
        per_day = day.value_counts().sort_index()
        fig = go.Figure(go.Scatter(x=per_day.index, y=per_day.values, mode="lines+markers",
                                   line=dict(color=theme.CYAN, width=2), fill="tozeroy",
                                   fillcolor="rgba(34,211,238,.12)"))
        fig.update_layout(title=dict(text="Scan volume", font=dict(size=13, color=theme.MUTED)))
        st.plotly_chart(ui.style_fig(fig), use_container_width=True, key="ins_vol")
    with b:
        order = ["phishing_like", "legitimate_like"]
        counts = [int((s2["stage2_label"] == x).sum()) for x in order]
        not_run = int((df["stage2_status"] != "completed").sum())
        fig = ui.donut(["phishing-like", "legitimate-like", "not run"], counts + [not_run],
                       [theme.ROSE, theme.TEAL, theme.MUTED], "Stage 2 transcript risk")
        st.plotly_chart(fig, use_container_width=True, key="ins_s2")

    a, b = st.columns(2)
    with a:
        fig = go.Figure(go.Histogram(x=s1["stage1_prob_ai"], nbinsx=20, marker_color=theme.VIOLET))
        fig.update_layout(title=dict(text="Distribution of P(AI-generated)", font=dict(size=13, color=theme.MUTED)),
                          bargap=.06)
        fig.update_xaxes(range=[0, 1], title="model-estimated probability")
        st.plotly_chart(ui.style_fig(fig), use_container_width=True, key="ins_h1")
    with b:
        fig = go.Figure(go.Histogram(x=s2["stage2_prob_phishing"], nbinsx=20, marker_color=theme.ROSE))
        fig.update_layout(title=dict(text="Distribution of P(phishing-like)", font=dict(size=13, color=theme.MUTED)),
                          bargap=.06)
        fig.update_xaxes(range=[0, 1], title="model-estimated probability")
        st.plotly_chart(ui.style_fig(fig), use_container_width=True, key="ins_h2")

    a, b = st.columns(2)
    both = df[df["stage1_label"].notna() & df["stage2_label"].notna()]
    with a:
        if both.empty:
            ui.empty_state("No scans with both stages", "Add transcripts to compare the two signals.")
        else:
            ct = pd.crosstab(both["stage1_label"], both["stage2_label"]).reindex(
                index=["human", "AI-generated"], columns=["legitimate_like", "phishing_like"], fill_value=0)
            fig = go.Figure(go.Heatmap(z=ct.values, x=["legitimate-like", "phishing-like"], y=["human", "AI-generated"],
                                       colorscale=[[0, theme.NAVY_800], [1, theme.CYAN]], text=ct.values,
                                       texttemplate="%{text}", showscale=False))
            fig.update_layout(title=dict(text="Voice × transcript (independent signals)",
                                         font=dict(size=13, color=theme.MUTED)))
            st.plotly_chart(ui.style_fig(fig), use_container_width=True, key="ins_cross")
            st.caption("An AI-generated voice is not automatically phishing, and a human voice is not proof of legitimacy.")
    with b:
        lang = df["language"].value_counts()
        fig = go.Figure(go.Bar(x=lang.values, y=lang.index, orientation="h", marker_color=theme.TEAL))
        fig.update_layout(title=dict(text="Scans by language", font=dict(size=13, color=theme.MUTED)))
        st.plotly_chart(ui.style_fig(fig), use_container_width=True, key="ins_lang")

    st.markdown("#### Highest model-estimated scores")
    t1, t2 = st.columns(2)
    with t1:
        top = s2.nlargest(5, "stage2_prob_phishing")[["analysis_id", "language", "stage2_prob_phishing"]]
        st.caption("Top P(phishing-like)")
        st.dataframe(top.rename(columns={"stage2_prob_phishing": "P(phishing-like)"}), hide_index=True, use_container_width=True)
    with t2:
        top = s1.nlargest(5, "stage1_prob_ai")[["analysis_id", "language", "stage1_prob_ai"]]
        st.caption("Top P(AI-generated)")
        st.dataframe(top.rename(columns={"stage1_prob_ai": "P(AI-generated)"}), hide_index=True, use_container_width=True)

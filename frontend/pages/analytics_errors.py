"""Analytics Dashboard · Error Analysis."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from backend import analytics_service
from backend.utils import fmt_bytes, fmt_dt
from frontend import auth
from frontend import components as ui
from frontend import state, theme

ORDER = ["invalid_audio", "missing_audio", "asr_failure", "model_failure", "api_failure", "database_error", "other"]


def _gt_block(title: str, labelled: int, correct: int, incorrect: int, unlabelled: int) -> None:
    st.markdown(f"**{title}**")
    c = st.columns(4)
    with c[0]:
        ui.kpi("With verified label", f"{labelled:,}", "can be scored", theme.CYAN)
    with c[1]:
        ui.kpi("Correct", f"{correct:,}", "prediction = verified label", theme.GREEN)
    with c[2]:
        ui.kpi("Incorrect", f"{incorrect:,}", "prediction ≠ verified label", theme.ROSE)
    with c[3]:
        ui.kpi("Unlabelled", f"{unlabelled:,}", "not scored - truth unknown", theme.AMBER)


def render(db: dict, flt: dict) -> None:
    e, err = state.safe_db(analytics_service.errors, auth.scoped(flt))
    if err:
        st.error(err)
        return
    cats, labels = e["categories"], e["labels"]
    cols = st.columns(4)
    for i, k in enumerate(ORDER):
        with cols[i % 4]:
            ui.kpi(labels[k], f"{cats[k]:,}", {"missing_audio": "recorded + currently missing on disk",
                                                "database_error": "incl. local log (DB was unreachable)"}.get(k, ""),
                   theme.ROSE if cats[k] else theme.CYAN)
    fig = go.Figure(go.Bar(x=[labels[k] for k in ORDER], y=[cats[k] for k in ORDER], marker_color=theme.ROSE,
                           text=[cats[k] for k in ORDER], textposition="outside"))
    fig.update_layout(title=dict(text="Error and failure distribution", font=dict(size=13, color=theme.MUTED)))
    st.plotly_chart(ui.style_fig(fig, 320), use_container_width=True, key="err_dist")

    s = e["storage"]
    st.markdown("#### Audio storage health")
    ui.kv_table([("Records with a stored recording", f"{s['records_with_audio']:,}"),
                 ("Files in audio storage", f"{s['files_on_disk']:,} ({fmt_bytes(s['bytes_on_disk'])})"),
                 ("Recording missing on disk", f"{s['missing_files']:,}"),
                 ("Orphan files (no matching record)", f"{s['orphan_files']:,}")])
    if e["missing_test_ids"]:
        st.warning("Missing recordings: " + ", ".join(e["missing_test_ids"][:20]))
    if e["orphan_keys"]:
        st.warning("Orphan files: " + ", ".join(e["orphan_keys"][:20]))

    st.markdown("#### Prediction correctness (verified ground truth only)")
    st.caption(e["note"])
    g = e["ground_truth"]
    _gt_block("Stage 1 · voice authenticity", g["voice_labelled"], g["voice_correct"], g["voice_incorrect"], g["voice_unlabelled"])
    _gt_block("Stage 2 · transcript phishing", g["phishing_labelled"], g["phishing_correct"], g["phishing_incorrect"], g["phishing_unlabelled"])
    if e["incorrect_predictions"]:
        df = pd.DataFrame(e["incorrect_predictions"])
        df["timestamp"] = df["timestamp"].map(fmt_dt)
        st.dataframe(df, hide_index=True, use_container_width=True)

    st.markdown("#### Failed and partial runs")
    rows = e["problem_runs"]
    if not rows:
        ui.empty_state("No failed or partial runs", "Everything recorded so far completed without errors.")
        return
    df = pd.DataFrame(rows)
    df["timestamp"] = df["timestamp"].map(fmt_dt)
    df["error_categories"] = df["error_categories"].map(lambda c: ", ".join(c))
    st.dataframe(df, hide_index=True, use_container_width=True)

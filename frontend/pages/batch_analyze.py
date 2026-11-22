"""Batch Analysis - upload dozens of calls at once, get risk triage, graphs, insights and exports."""
from __future__ import annotations

import time
from datetime import datetime
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from backend import batch, batch_analytics as ba, batch_reports, phishing_rules
from backend.asr import get_asr
from backend.inference import get_registry
from backend.risk import LEVEL_COLORS, LEVEL_ORDER, level_for
from config.settings import LANGUAGES
from database import repository
from frontend import auth
from frontend import components as ui
from frontend import state, theme

LEVEL_BADGE = {"Low": "green", "Medium": "amber", "High": "rose", "Critical": "rose", "Not assessed": "grey"}
S_RES, S_META, S_UP = "batch_rows", "batch_meta", "batch_up_n"


# ------------------------------------------------------------------ helpers
def _lvl_badge(level: str) -> str:
    return ui.badge(level, LEVEL_BADGE.get(level, "grey"))


@st.cache_data(show_spinner=False, max_entries=4)
def _collect_cached(sig: tuple, payload: tuple) -> batch.CollectResult:
    """Parse the uploads once per distinct upload set (``sig`` identifies it; ``payload`` holds the bytes)."""
    return batch.collect_inputs(list(payload))


def _chips(reg, db: dict) -> None:
    chips = "".join(ui.chip(m["title"].split("·")[0].strip(), m["loaded"], "ready" if m["loaded"] else "unavailable")
                    for m in reg.status())
    chips += ui.chip("PostgreSQL", db["ok"], "connected" if db["ok"] else "offline")
    st.markdown(chips, unsafe_allow_html=True)
    for m in reg.status():
        if not m["loaded"]:
            st.warning(f"{m['title']} is unavailable — {m['error']}. Files will be marked failed for that stage "
                       "(no substitute prediction is made).", icon=":material/error:")


# ------------------------------------------------------------------ upload + run
def _upload_and_run(rt, reg, db) -> None:
    n_key = st.session_state.setdefault(S_UP, 0)
    ups = st.file_uploader(
        "Audio files (WAV · MP3 · FLAC · OGG), a ZIP of audio, and optionally transcripts "
        "(`name.txt` next to each audio file, or one `transcripts.csv` with columns filename,transcript)",
        type=batch.UPLOAD_TYPES, accept_multiple_files=True, key=f"batch_up_{n_key}")
    if not ups:
        ui.empty_state("Drop 40-50 call recordings here",
                       f"Up to {batch.MAX_BATCH_FILES} files per batch · {rt.max_upload_mb} MB and "
                       f"{rt.max_audio_seconds:g} s per recording. Need test data? Run "
                       "`python tools/generate_demo_calls.py` (synthetic files) and upload the ZIP.")
        return
    pairs = tuple((u.name, u.getvalue()) for u in ups)
    sig = tuple((n, len(b)) for n, b in pairs)
    col = _collect_cached(sig, pairs)

    m = st.columns(4)
    m[0].metric("Audio files", len(col.items))
    m[1].metric("Transcripts matched", col.transcripts_matched)
    m[2].metric("Duplicates skipped", len(col.duplicates))
    m[3].metric("Rejected / skipped", len(col.problems))
    for msg in col.notes:
        st.caption(msg)
    if col.duplicates:
        with st.expander(f"Duplicate files skipped ({len(col.duplicates)})"):
            st.markdown("\n".join(f"- {d}" for d in col.duplicates))
    if col.problems:
        with st.expander(f"Problems ({len(col.problems)})", expanded=True):
            st.markdown("\n".join(f"- {p}" for p in col.problems))
    if not col.items:
        st.error("No analysable audio files were found in the upload.", icon=":material/block:")
        return
    with st.expander("Files in this batch", expanded=False):
        st.dataframe(pd.DataFrame([{"File": i.filename, "Size (KB)": round(len(i.data) / 1024, 1),
                                    "Transcript": "provided" if i.transcript else "—"} for i in col.items]),
                     hide_index=True, use_container_width=True)

    asr_st = get_asr().status()
    asr_ok = asr_st["enabled"] and asr_st["package_installed"]
    need_tx = sum(1 for i in col.items if not i.transcript)

    c1, c2, c3 = st.columns(3)
    lang = c1.selectbox("Language of the calls", LANGUAGES, index=LANGUAGES.index(rt.default_language), key="bt_lang")
    workers = c2.slider("Parallel workers", 1, 4, 1, key="bt_workers",
                        help="Speeds up voice analysis. Automatic transcription always runs one file at a time.")
    persist = c3.checkbox("Save results to PostgreSQL", value=bool(db["ok"]), disabled=not db["ok"], key="bt_persist",
                          help="Saved calls appear in History and in the Analytics Dashboard.")
    if not db["ok"]:
        c3.caption("Database offline: results are shown here and can be exported, but are not saved.")
    auto_tx = st.checkbox(
        f"Auto-transcribe the {need_tx} file(s) without a transcript (Faster-Whisper)",
        value=bool(asr_ok and need_tx), disabled=not (asr_ok and need_tx), key="bt_asr",
        help="Needs faster-whisper. Slower: roughly real-time on CPU with the 'small' model.")
    if need_tx and not asr_ok:
        st.caption("Speech-to-text is unavailable, so calls without a transcript will be marked "
                   f"**Not assessed** for phishing ({asr_st['package_error'] or 'ASR disabled in .env'}). "
                   "Provide transcripts via `.txt` / `transcripts.csv` to assess them.")
    consent = st.checkbox("I have the speakers' consent to keep these recordings in controlled audio storage",
                          value=False, key="bt_consent", disabled=not (persist and rt.keep_audio_files),
                          help="Only needed to replay audio from History later. Otherwise audio is deleted after analysis.")

    if st.button(f"Analyze {len(col.items)} file(s)", type="primary", icon=":material/radar:",
                 use_container_width=True, key="bt_go"):
        bar = st.progress(0.0, text="Starting…")
        live = st.empty()
        recent: list[dict] = []

        def on_progress(done: int, total: int, row: dict) -> None:
            recent.append(row)
            bar.progress(done / total, text=f"{done}/{total} · {row['file']} → {row['risk_level']}")
            live.dataframe(pd.DataFrame([{"File": r["file"], "Status": r["status"], "Risk": r["risk_level"],
                                          "Score": r["risk_score"], "Voice": r["voice_label"] or "—"}
                                         for r in recent[-6:]]), hide_index=True, use_container_width=True)

        t0 = time.perf_counter()
        try:
            rows = batch.run_batch(col.items, lang, rt=rt, registry=reg, auto_transcribe=bool(auto_tx),
                                   persist=bool(persist and db["ok"]), store_audio=bool(consent),
                                   workers=workers, progress=on_progress, user_id=auth.user_id())
        except Exception as exc:  # noqa: BLE001
            st.error(f"Batch failed unexpectedly: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}",
                     icon=":material/error:")
            return
        st.session_state[S_RES] = rows
        st.session_state[S_META] = {"id": datetime.now().strftime("%Y%m%d-%H%M%S"), "language": lang,
                                    "wall_seconds": time.perf_counter() - t0, "persisted": bool(persist and db["ok"]),
                                    "created": datetime.now().strftime("%d %b %Y, %H:%M"), "pdf": None}
        st.session_state.pop("bt_detail", None)
        st.rerun()


# ------------------------------------------------------------------ charts
def _level_donut(df: pd.DataFrame) -> go.Figure:
    vc = df["risk_level"].astype(str).value_counts()
    labels = [k for k in LEVEL_ORDER if vc.get(k, 0)]
    return ui.donut(labels, [int(vc[k]) for k in labels], [LEVEL_COLORS[k] for k in labels], "Risk level distribution")


def _voice_donut(df: pd.DataFrame) -> go.Figure:
    vc = df["voice_label"].value_counts()
    labels = ["human", "AI-generated"]
    return ui.donut(labels, [int(vc.get(k, 0)) for k in labels], [theme.CYAN, theme.VIOLET], "Voice authenticity (Stage 1)")


def _hist(df: pd.DataFrame) -> go.Figure:
    h = ba.histogram_bins(df)
    mids = [5 + 10 * i for i in range(len(h))]
    fig = go.Figure(go.Bar(x=h["bin"], y=h["calls"], marker_color=[LEVEL_COLORS[level_for(m)] for m in mids],
                           text=h["calls"], textposition="outside"))
    fig.update_layout(title=dict(text="Risk score distribution", font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(title="Risk score (0-100)")
    fig.update_yaxes(title="Calls")
    return ui.style_fig(fig, 320)


def _top_bar(df: pd.DataFrame, n: int = 15) -> go.Figure:
    d = df[df["risk_score"].notna()].sort_values("risk_score", ascending=False).head(n).iloc[::-1]
    fig = go.Figure(go.Bar(x=d["risk_score"], y=d["file"], orientation="h",
                           marker_color=[LEVEL_COLORS.get(str(x), "#888") for x in d["risk_level"]],
                           text=d["risk_score"].round(0).astype(int), textposition="outside",
                           customdata=d[["risk_level", "p_ai"]].values,
                           hovertemplate="%{y}<br>risk %{x:.0f} (%{customdata[0]})<br>P(AI) %{customdata[1]:.0%}<extra></extra>"))
    fig.update_layout(title=dict(text=f"Top {len(d)} calls by risk score", font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(range=[0, 110], title="Risk score")
    return ui.style_fig(fig, max(300, 26 * len(d) + 90))


def _tactic_bar(df: pd.DataFrame) -> go.Figure | None:
    tc = ba.tactic_counts(df)
    if tc.empty:
        return None
    t = tc.iloc[::-1]
    fig = go.Figure(go.Bar(x=t["calls"], y=t["tactic"], orientation="h", marker_color=theme.ROSE,
                           text=t["calls"], textposition="outside"))
    fig.update_layout(title=dict(text="Scam tactics detected (calls containing each)", font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(title="Calls")
    return ui.style_fig(fig, max(300, 38 * len(t) + 90))


def _voice_vs_risk(df: pd.DataFrame) -> go.Figure | None:
    d = df[df["p_ai"].notna() & df["risk_score"].notna()]
    if d.empty:
        return None
    fig = go.Figure()
    for lvl in LEVEL_ORDER:
        x = d[d["risk_level"].astype(str) == lvl]
        if x.empty:
            continue
        fig.add_trace(go.Scatter(x=x["p_ai"], y=x["risk_score"], mode="markers", name=lvl, text=x["file"],
                                 marker=dict(size=11, color=LEVEL_COLORS[lvl], line=dict(color=theme.NAVY_950, width=1)),
                                 hovertemplate="%{text}<br>P(AI) %{x:.0%} · risk %{y:.0f}<extra></extra>"))
    fig.add_vline(x=0.7, line_dash="dash", line_color=theme.MUTED, opacity=.6)
    fig.add_hline(y=45, line_dash="dash", line_color=theme.MUTED, opacity=.6)
    fig.add_annotation(x=0.98, y=98, text="AI voice + scam-like", showarrow=False, xanchor="right", font=dict(color=theme.ROSE, size=11))
    fig.update_layout(title=dict(text="Voice authenticity vs phishing risk (top-right = review first)",
                                 font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(title="P(AI-generated voice) · model estimate", range=[-0.02, 1.02], tickformat=".0%")
    fig.update_yaxes(title="Risk score", range=[-3, 103])
    return ui.style_fig(fig, 340)


def _ml_vs_rules(df: pd.DataFrame) -> go.Figure | None:
    d = df[df["ml_phish_prob"].notna() & df["rule_score"].notna()]
    if d.empty:
        return None
    fig = go.Figure(go.Scatter(x=d["rule_score"], y=d["ml_phish_prob"] * 100, mode="markers", text=d["file"],
                               marker=dict(size=11, color=[LEVEL_COLORS.get(str(l), "#888") for l in d["risk_level"]],
                                           line=dict(color=theme.NAVY_950, width=1)),
                               hovertemplate="%{text}<br>rules %{x:.0f} · ML %{y:.0f}%<extra></extra>"))
    fig.update_layout(title=dict(text="Rule engine vs Stage 2 ML model (agreement check)", font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(title="Rule-engine score", range=[-3, 103])
    fig.update_yaxes(title="P(phishing-like) % · ML", range=[-3, 103])
    return ui.style_fig(fig, 340)


def _heatmap(df: pd.DataFrame) -> go.Figure | None:
    files, tactics, z = ba.tactic_matrix(df, 20)
    if not files or not tactics:
        return None
    fig = go.Figure(go.Heatmap(z=z, x=tactics, y=files, showscale=False, xgap=2, ygap=2,
                               colorscale=[[0, theme.NAVY_700], [1, theme.ROSE]]))
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(tickangle=-30)
    fig.update_layout(title=dict(text="Which tactics appear in which risky calls (top 20)", font=dict(size=13, color=theme.MUTED)))
    return ui.style_fig(fig, max(320, 24 * len(files) + 150))


def _duration_hist(df: pd.DataFrame) -> go.Figure | None:
    d = df["duration_s"].dropna()
    if d.empty:
        return None
    fig = go.Figure(go.Histogram(x=d, nbinsx=12, marker_color=theme.TEAL))
    fig.update_layout(title=dict(text="Call duration distribution", font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(title="Seconds")
    fig.update_yaxes(title="Calls")
    return ui.style_fig(fig, 300)


def _proc_time(df: pd.DataFrame) -> go.Figure | None:
    d = df[df["status"].isin(ba.ANALYSED)]
    if d.empty:
        return None
    fig = go.Figure(go.Scatter(x=list(range(1, len(d) + 1)), y=d["processing_ms"] / 1000, mode="lines+markers",
                               line=dict(color=theme.CYAN), text=d["file"],
                               hovertemplate="%{text}<br>%{y:.2f} s<extra></extra>"))
    fig.update_layout(title=dict(text="Processing time per file", font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(title="File #")
    fig.update_yaxes(title="Seconds")
    return ui.style_fig(fig, 300)


def _gauge(score: float | None, level: str) -> go.Figure:
    fig = go.Figure(go.Indicator(
        mode="gauge+number", value=0 if score is None else score,
        number=dict(font=dict(color="#fff"), suffix="" if score is not None else " n/a"),
        gauge=dict(axis=dict(range=[0, 100], tickcolor=theme.MUTED), bar=dict(color=LEVEL_COLORS.get(level, theme.MUTED)),
                   bgcolor="rgba(0,0,0,0)", borderwidth=0,
                   steps=[dict(range=[0, 20], color="rgba(52,211,153,.18)"), dict(range=[20, 45], color="rgba(251,191,36,.18)"),
                          dict(range=[45, 70], color="rgba(251,146,60,.20)"), dict(range=[70, 100], color="rgba(239,68,68,.22)")])))
    return ui.style_fig(fig, 220)


def _plot(fig: go.Figure | None, key: str, empty: str) -> None:
    if fig is None:
        ui.empty_state("Nothing to plot", empty)
    else:
        st.plotly_chart(fig, use_container_width=True, key=key)


# ------------------------------------------------------------------ results
def _kpis(s: dict) -> None:
    c = st.columns(6)
    with c[0]:
        ui.kpi("Files analysed", f"{s['analysed']}/{s['total']}",
               f"{s['invalid']} invalid · {s['failed']} failed", theme.CYAN)
    with c[1]:
        ui.kpi("High + Critical", str(s["high_critical"]),
               "—" if s["high_critical_pct"] is None else f"{s['high_critical_pct']:.0%} of assessed", theme.ROSE)
    with c[2]:
        ui.kpi("Average risk", "—" if s["avg_risk"] is None else f"{s['avg_risk']:.0f}",
               "" if s["max_risk"] is None else f"highest {s['max_risk']:.0f}", theme.AMBER)
    with c[3]:
        ui.kpi("AI-generated voices", str(s["ai_voice"]),
               "—" if s["ai_voice_pct"] is None else f"{s['ai_voice_pct']:.0%} of analysed", theme.VIOLET)
    with c[4]:
        ui.kpi("Not assessed", str(s["not_assessed"]), "no transcript", theme.MUTED)
    with c[5]:
        ui.kpi("Throughput", "—" if not s["files_per_minute"] else f"{s['files_per_minute']:.1f}/min",
               f"{s['total_audio_minutes']:.1f} min of audio", theme.TEAL)


def _tab_overview(df: pd.DataFrame) -> None:
    a, b = st.columns(2)
    with a:
        st.plotly_chart(_level_donut(df), use_container_width=True, key="bt_c_levels")
    with b:
        st.plotly_chart(_voice_donut(df), use_container_width=True, key="bt_c_voice")
    a, b = st.columns(2)
    with a:
        st.plotly_chart(_hist(df), use_container_width=True, key="bt_c_hist")
    with b:
        _plot(_top_bar(df) if df["risk_score"].notna().any() else None, "bt_c_top", "No call could be risk-scored (no transcripts).")
    a, b = st.columns(2)
    with a:
        _plot(_tactic_bar(df), "bt_c_tactic", "No scam tactics were detected in this batch.")
    with b:
        _plot(_voice_vs_risk(df), "bt_c_scatter", "Needs both a voice result and a risk score.")
    a, b = st.columns(2)
    with a:
        _plot(_heatmap(df), "bt_c_heat", "No tactic matches to show.")
    with b:
        _plot(_ml_vs_rules(df), "bt_c_agree", "Needs transcripts so that both detectors can run.")
    a, b = st.columns(2)
    with a:
        _plot(_duration_hist(df), "bt_c_dur", "No durations available.")
    with b:
        _plot(_proc_time(df), "bt_c_proc", "No processing times available.")


def _tab_triage(df: pd.DataFrame) -> None:
    st.caption("Calls ordered by review priority (risk score, then AI-voice probability). Start at the top.")
    c1, c2 = st.columns([2, 3])
    levels = c1.multiselect("Risk levels", LEVEL_ORDER, default=["Critical", "High"], key="bt_lv")
    q = c2.text_input("Search file name", key="bt_q", placeholder="e.g. call_012")
    t = ba.triage(df)
    if levels:
        t = t[t["risk_level"].astype(str).isin(levels)]
    if q.strip():
        t = t[t["file"].str.contains(q.strip(), case=False, na=False, regex=False)]
    if t.empty:
        ui.empty_state("No calls match", "Change the filters above, or this batch contains no calls at that risk level.")
        return
    view = pd.DataFrame({
        "File": t["file"], "Risk": t["risk_level"].astype(str), "Score": t["risk_score"],
        "Voice": t["voice_label"].fillna("—"), "P(AI) %": t["p_ai"] * 100, "ML P(phishing) %": t["ml_phish_prob"] * 100,
        "Tactics": t["tactic_keys"].map(lambda ks: ", ".join(phishing_rules.TACTIC_BY_KEY[k].label for k in (ks or []) if k in phishing_rules.TACTIC_BY_KEY) or "—"),
        "Transcript": t["transcript_source"].map({"user": "provided", "asr": "auto (ASR)", "none": "—"}).fillna("—"),
    })
    st.dataframe(view, hide_index=True, use_container_width=True, column_config={
        "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
        "P(AI) %": st.column_config.ProgressColumn("P(AI) %", min_value=0, max_value=100, format="%d"),
        "ML P(phishing) %": st.column_config.ProgressColumn("ML P(phishing) %", min_value=0, max_value=100, format="%d"),
        "Tactics": st.column_config.TextColumn("Tactics", width="large")})


def _tab_detail(rows: list[dict], df: pd.DataFrame) -> None:
    order = list(ba.triage(df)["file"])
    by = {r["file"]: r for r in rows}
    default = order[0] if order else None
    name = st.selectbox("Call", order, index=0 if default else None, key="bt_detail",
                        format_func=lambda f: f"{f}  ·  {by[f]['risk_level']}" + ("" if by[f]['risk_score'] is None else f" ({by[f]['risk_score']:.0f})"))
    if not name:
        return
    r = by[name]
    head = _lvl_badge(r["risk_level"]) + " " + ui.badge(r["status"], {"completed": "green", "partial": "amber"}.get(r["status"], "rose"))
    st.markdown(f"<div class='vg-verdict' style='font-size:1.25rem'>{escape(name)}</div>{head}", unsafe_allow_html=True)
    if r["status"] in ("invalid", "failed"):
        st.error(r.get("error") or "This file could not be analysed.", icon=":material/error:")
        return
    a, b, c = st.columns([2, 2, 3])
    with a:
        st.plotly_chart(_gauge(r["risk_score"], r["risk_level"]), use_container_width=True, key="bt_d_gauge")
        st.caption("Combined risk score (0-100). Triage aid, not proof of fraud.")
    with b:
        voice_ai = r["voice_label"] == "AI-generated"
        inner = (ui.badge(r["voice_label"] or "no result", "violet" if voice_ai else "cyan")
                 + ui.prob_bar("P(human) · model estimate", r["p_human"], theme.CYAN)
                 + ui.prob_bar("P(AI-generated) · model estimate", r["p_ai"], theme.VIOLET)
                 + "<div style='height:.4rem'></div>"
                 + (ui.badge((r["ml_label"] or "").replace("_", "-"), "rose" if r["ml_label"] == "phishing_like" else "green")
                    if r["ml_label"] else ui.badge("ML not run", "grey"))
                 + ui.prob_bar("Stage 2 ML P(phishing-like)", r["ml_phish_prob"], theme.ROSE)
                 + ui.prob_bar("Rule-engine score", None if r["rule_score"] is None else r["rule_score"] / 100, theme.AMBER))
        ui.card("Signals", inner)
    with c:
        notes = r.get("risk_notes") or []
        body = "".join(f"<div class='vg-tx' style='margin:.25rem 0'>• {escape(n)}</div>" for n in notes) or \
            "<div class='vg-sub'>No additional notes.</div>"
        ui.card("Reviewer notes", body)
    tactics = r.get("tactics") or []
    st.markdown("##### Why was it flagged?")
    if tactics:
        for t in tactics:
            with st.expander(f"{t['label']}  ·  {t['hits']} hit(s)", expanded=False):
                st.caption(t["why"])
                if t.get("matches"):
                    st.markdown("Matched phrases: " + " ".join(f"`{m}`" for m in t["matches"]))
    else:
        st.caption("No scam tactics were detected." if r["transcript_chars"] else "No transcript, so no tactic analysis was possible.")
    st.markdown("##### Transcript")
    if r.get("transcript"):
        src = {"user": "provided", "asr": "auto-transcribed (may contain recognition errors)"}.get(r["transcript_source"], "")
        st.caption(f"Source: {src}. Highlighted phrases triggered the rule engine.")
        st.markdown(f"<div class='vg-card'><div class='vg-tx'>{phishing_rules.highlight_html(r['transcript'], r.get('highlights') or [])}</div></div>",
                    unsafe_allow_html=True)
    elif r["transcript_chars"]:
        st.caption("A transcript was analysed, but transcript storage is switched off in Settings.")
    else:
        st.caption("No transcript available for this call.")
    if r.get("envelope"):
        env = r["envelope"]
        fig = go.Figure()
        fig.add_trace(go.Scatter(y=env, fill="tozeroy", line=dict(color=theme.CYAN, width=1), fillcolor="rgba(34,211,238,.25)"))
        fig.add_trace(go.Scatter(y=[-v for v in env], fill="tozeroy", line=dict(color=theme.TEAL, width=1), fillcolor="rgba(20,184,166,.25)"))
        fig.update_layout(showlegend=False, title=dict(text="Waveform envelope", font=dict(size=13, color=theme.MUTED)))
        fig.update_xaxes(showticklabels=False)
        st.plotly_chart(ui.style_fig(fig, 200), use_container_width=True, key="bt_d_wave")
    for w in (r.get("warnings") or []):
        st.caption(f"⚠ {w}")
    if r.get("saved") and r.get("analysis_id"):
        row, err = state.safe_db(repository.get_analysis, r["analysis_id"], auth.scope_user_id())
        if row:
            st.button("Open full report", icon=":material/open_in_new:", key="bt_open", on_click=state.open_result, args=(row,))


def _tab_all(df: pd.DataFrame) -> None:
    view = pd.DataFrame({
        "File": df["file"], "Status": df["status"], "Risk": df["risk_level"].astype(str), "Score": df["risk_score"],
        "Voice": df["voice_label"].fillna("—"), "P(AI) %": df["p_ai"] * 100,
        "ML": df["ml_label"].fillna("—").str.replace("_", "-"), "ML P(phishing) %": df["ml_phish_prob"] * 100, "Rule score": df["rule_score"], "Duration (s)": df["duration_s"].round(2),
        "Time (s)": (df["processing_ms"] / 1000).round(2), "Saved": df["saved"].fillna(False).astype(bool),
        "Error": df["error"].fillna("")})
    st.dataframe(view, hide_index=True, use_container_width=True, column_config={
        "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
        "P(AI) %": st.column_config.ProgressColumn("P(AI) %", min_value=0, max_value=100, format="%d"),
        "ML P(phishing) %": st.column_config.ProgressColumn("ML P(phishing) %", min_value=0, max_value=100, format="%d")})


def _tab_export(rows: list[dict], s: dict, lines: list[str], df: pd.DataFrame, meta: dict) -> None:
    bid = meta["id"]
    st.caption("Exports contain every file's result. The PDF includes the graphs and key findings "
               "(non-Latin transcript text is omitted from the PDF; use CSV/JSON for full text).")
    c = st.columns(3)
    c[0].download_button("CSV (all calls)", batch_reports.rows_csv(rows), f"vishguard_batch_{bid}.csv", "text/csv",
                         icon=":material/table:", use_container_width=True, key="bt_dl_csv")
    c[1].download_button("JSON (full detail)", batch_reports.batch_json(rows, s, lines), f"vishguard_batch_{bid}.json",
                         "application/json", icon=":material/data_object:", use_container_width=True, key="bt_dl_json")
    try:
        if not meta.get("pdf"):
            meta["pdf"] = batch_reports.batch_pdf(rows, s, lines, df)
        c[2].download_button("PDF report with graphs", meta["pdf"], f"vishguard_batch_{bid}.pdf", "application/pdf",
                             icon=":material/picture_as_pdf:", use_container_width=True, key="bt_dl_pdf", type="primary")
    except Exception as exc:  # noqa: BLE001
        c[2].caption(f"PDF unavailable: {str(exc).splitlines()[0][:90] if str(exc) else type(exc).__name__}")


def _results(rows: list[dict], meta: dict) -> None:
    df = ba.to_frame(rows)
    s = ba.summary(df, meta.get("wall_seconds"))
    lines = ba.insights(df, s)
    st.markdown(f"<div class='vg-sub'>Batch {escape(meta['id'])} · {escape(meta['created'])} · language {escape(meta['language'])} · "
                f"{'saved to PostgreSQL' if meta['persisted'] else 'not saved to the database'}</div>", unsafe_allow_html=True)
    _kpis(s)
    st.write("")
    ui.card("Key findings", "".join(f"<div class='vg-tx' style='margin:.3rem 0'>• {escape(x)}</div>" for x in lines))
    st.write("")
    tabs = st.tabs(["Graphs", "Triage", "Call detail", "All files", "Export"])
    with tabs[0]:
        _tab_overview(df)
    with tabs[1]:
        _tab_triage(df)
    with tabs[2]:
        _tab_detail(rows, df)
    with tabs[3]:
        _tab_all(df)
    with tabs[4]:
        _tab_export(rows, s, lines, df, meta)
    st.info("Risk score = transcript evidence (rule engine + experimental ML model) with a small boost when an "
            "AI-generated voice reads a scam-like script. Calls without transcript are *Not assessed*. "
            "This is a screening aid for human review, not proof of fraud.", icon=":material/balance:")


def _reset() -> None:
    for k in (S_RES, S_META, "bt_detail"):
        st.session_state.pop(k, None)
    st.session_state[S_UP] = st.session_state.get(S_UP, 0) + 1


def render() -> None:
    ui.page_header("Batch Analysis", "Upload 40-50 calls at once: voice authenticity, phishing detection, graphs and a triage list.")
    rt, _ = state.get_runtime()
    reg = get_registry()
    db = state.db_status()
    _chips(reg, db)
    rows, meta = st.session_state.get(S_RES), st.session_state.get(S_META)
    if rows:
        top = st.columns([4, 1])
        top[1].button("New batch", icon=":material/add:", on_click=_reset, use_container_width=True, key="bt_new")
        _results(rows, meta)
    else:
        _upload_and_run(rt, reg, db)

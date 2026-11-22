"""Shared renderer for one analysis row (used by Results and History)."""
from __future__ import annotations

from html import escape

import plotly.graph_objects as go
import streamlit as st

from backend import phishing_rules, reports
from backend.pipeline import INTERPRETATION, STAGE2_SKIPPED_TEXT
from backend.utils import fmt_bytes, fmt_dt, pct
from frontend import components as ui
from frontend import theme

STATUS_KIND = {"completed": "green", "partial": "amber", "failed": "rose"}


def _stage1_card(row: dict) -> None:
    if row["stage1_status"] == "completed":
        ai = row["stage1_label"] == "AI-generated"
        kind, color = ("violet", theme.VIOLET) if ai else ("cyan", theme.CYAN)
        inner = (f'{ui.badge(row["stage1_label"], kind)}'
                 f'<div class="vg-verdict">{escape(row["stage1_label"])}</div>'
                 + ui.prob_bar("P(human) · model estimate", row["stage1_prob_human"], theme.CYAN)
                 + ui.prob_bar("P(AI-generated) · model estimate", row["stage1_prob_ai"], theme.VIOLET)
                 + f'<div class="vg-note">Model: {escape(row.get("stage1_model_version") or "—")}. '
                   'Probabilities are uncalibrated estimates, not confidence guarantees.</div>')
    else:
        inner = (ui.badge("Stage 1 failed", "rose") + '<div class="vg-verdict">No prediction</div>'
                 f'<div class="vg-note">{escape(row.get("stage1_error") or "Unknown error")}</div>')
    ui.card("Stage 1 · Voice authenticity", inner)


def _stage2_card(row: dict) -> None:
    st2 = row["stage2_status"]
    if st2 == "completed":
        ph = row["stage2_label"] == "phishing_like"
        inner = (f'{ui.badge(row["stage2_label"].replace("_", "-"), "rose" if ph else "green")}'
                 f'<div class="vg-verdict">{escape(row["stage2_label"].replace("_", " "))}</div>'
                 + ui.prob_bar("P(phishing-like) · model estimate", row["stage2_prob_phishing"], theme.ROSE)
                 + ui.prob_bar("P(legitimate-like) · model estimate", row["stage2_prob_legitimate"], theme.TEAL)
                 + f'<div class="vg-note">Model: {escape(row.get("stage2_model_version") or "—")}. '
                   'Experimental; trained on synthetic data. Not proof of fraud.</div>')
    elif st2 == "skipped":
        inner = (ui.badge("Not run", "grey") + f'<div class="vg-verdict">{escape(STAGE2_SKIPPED_TEXT)}</div>'
                 '<div class="vg-note">No transcript available. Paste one, or tick “Auto-transcribe” on the '
                 'Analyze page (needs faster-whisper installed) to run Stage 2.</div>')
    else:
        inner = (ui.badge("Stage 2 failed", "rose") + '<div class="vg-verdict">No prediction</div>'
                 f'<div class="vg-note">{escape(row.get("stage2_error") or "Unknown error")}</div>')
    ui.card("Stage 2 · Transcript phishing risk", inner)


LEVEL_BADGE = {"Low": "green", "Medium": "amber", "High": "rose", "Critical": "rose", "Not assessed": "grey"}


def _risk_card(row: dict) -> None:
    """Combined phishing-risk card (rule engine + Stage 2 ML + Stage 1 voice)."""
    rk = row.get("risk") or (row.get("details") or {}).get("risk")
    if not rk:
        return
    level = rk.get("level", "Not assessed")
    score = rk.get("score")
    inner = (ui.badge(level, LEVEL_BADGE.get(level, "grey"))
             + f'<div class="vg-verdict">{"—" if score is None else f"{score}/100"} combined phishing risk</div>')
    if score is not None:
        inner += ui.prob_bar("Risk score", score / 100, {"Low": theme.GREEN, "Medium": theme.AMBER}.get(level, theme.ROSE))
    for t in (rk.get("tactics") or [])[:6]:
        ph = ", ".join(escape(m) for m in (t.get("matches") or [])[:3])
        inner += (f'<div class="vg-tx" style="margin:.3rem 0">• <b>{escape(t["label"])}</b>'
                  + (f' <span class="vg-sub">— "{ph}"</span>' if ph else "") + "</div>")
    for n in rk.get("notes") or []:
        inner += f'<div class="vg-note">{escape(n)}</div>'
    ui.card("Phishing risk · rules + ML + voice", inner)


def _waveform(env: list[float]) -> go.Figure:
    x = list(range(len(env)))
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=x, y=env, fill="tozeroy", line=dict(color=theme.CYAN, width=1),
                             fillcolor="rgba(34,211,238,.25)", name="peak"))
    fig.add_trace(go.Scatter(x=x, y=[-v for v in env], fill="tozeroy", line=dict(color=theme.TEAL, width=1),
                             fillcolor="rgba(20,184,166,.25)", name="peak (−)"))
    fig.update_layout(showlegend=False, title=dict(text="Waveform envelope (analysed segment)",
                      font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(showticklabels=False)
    return ui.style_fig(fig, 240)


def _features(feat: list[float]) -> go.Figure:
    idx = list(range(1, 21))
    fig = go.Figure()
    fig.add_trace(go.Bar(x=idx, y=feat[:20], name="MFCC mean", marker_color=theme.CYAN))
    fig.add_trace(go.Bar(x=idx, y=feat[20:], name="MFCC std", marker_color=theme.VIOLET))
    fig.update_layout(barmode="group", title=dict(text="Stage 1 input: 20 MFCC means + 20 MFCC std (40 features)",
                      font=dict(size=13, color=theme.MUTED)))
    fig.update_xaxes(title="MFCC coefficient")
    return ui.style_fig(fig, 300)


def render(row: dict, show_raw_json: bool = False, key: str = "res") -> None:
    c1, c2 = st.columns([3, 2])
    with c1:
        st.markdown(
            f'<div class="vg-pagehead"><h1 style="font-size:1.4rem">Analysis '
            f'<code>{escape(row["analysis_id"])}</code></h1></div>', unsafe_allow_html=True)
    with c2:
        extra = ui.badge("DEMO MODE", "amber") + " " if row.get("demo_mode") else ""
        st.markdown(f'<div style="text-align:right">{extra}{ui.badge(row["status"], STATUS_KIND[row["status"]])} '
                    f'{ui.badge(escape(row["language"]), "grey")}</div>', unsafe_allow_html=True)
    st.caption(f"{fmt_dt(row.get('created_at'))} · processed in {row.get('processing_ms', 0)} ms")

    if row.get("saved") is False:
        st.error(f"This result could **not** be saved to PostgreSQL: {row.get('save_error')}. "
                 "It is shown here only and will not appear in History.", icon=":material/database_off:")
    elif row.get("saved"):
        st.success("Saved to PostgreSQL and read back from the database.", icon=":material/check_circle:")

    a, b = st.columns(2)
    with a:
        _stage1_card(row)
    with b:
        _stage2_card(row)
    _risk_card(row)
    st.info(INTERPRETATION, icon=":material/balance:")

    warns = row.get("warnings") or []
    if warns:
        with st.expander(f"Warnings ({len(warns)})", expanded=True):
            for w in warns:
                st.markdown(f"- {w}")

    details = row.get("details") or {}
    pre = details.get("preprocessing") or {}
    tabs = st.tabs(["Metadata", "Signal & features", "Transcript"])
    with tabs[0]:
        ui.kv_table([
            ("File", row.get("original_filename", "—")), ("Source", row.get("source", "—")),
            ("Size", fmt_bytes(row.get("size_bytes"))),
            ("Duration", f"{row.get('duration_seconds', 0):.2f} s"),
            ("Sample rate / channels", f"{row.get('sample_rate') or '—'} Hz / {row.get('channels') or '—'}"),
            ("Analysed by Stage 1", f"{pre['analyzed_seconds']} s @ {pre['sample_rate_used']} Hz mono"
             if "analyzed_seconds" in pre else "—"),
            ("SHA-256", row.get("sha256", "—")),
            ("Stage 1 version", row.get("stage1_model_version") or "—"),
            ("Stage 2 version", row.get("stage2_model_version") or "—"),
            ("Audio file kept on disk", "yes (controlled storage)" if row.get("stored_path")
             else "no (deleted after analysis)"),
        ])
        if row.get("stored_path") and row.get("analysis_id"):  # replay the original recording
            try:
                from backend import history_service
                from frontend import auth

                data, ctype, _ = history_service.load_audio(row["analysis_id"], auth.scope_user_id())
                st.audio(data, format=ctype)
            except Exception:  # noqa: BLE001 - missing/deleted file must not break the report
                st.caption("The stored recording is no longer available.")
    with tabs[1]:
        if pre.get("envelope"):
            st.plotly_chart(_waveform(pre["envelope"]), use_container_width=True, key=f"{key}_wave")
            m = st.columns(4)
            m[0].metric("RMS level", pre.get("rms", "—"))
            m[1].metric("Peak", pre.get("peak", "—"))
            m[2].metric("Near-silent", pct(pre.get("silent_fraction"), 0))
            m[3].metric("Clipped", pct(pre.get("clipped_fraction"), 2))
        if details.get("features"):
            st.plotly_chart(_features(details["features"]), use_container_width=True, key=f"{key}_feat")
        if not pre.get("envelope") and not details.get("features"):
            st.caption("No signal diagnostics were stored for this analysis.")
    with tabs[2]:
        src = details.get("transcript_source")
        asr = details.get("asr") or {}
        if src == "asr":
            st.markdown(ui.badge("Auto-transcribed (Faster-Whisper)", "amber"), unsafe_allow_html=True)
            st.caption(f"Detected language: {asr.get('language', '—')} "
                       f"(probability {asr.get('language_probability', '—')}) · model {asr.get('model_size', '—')} · "
                       f"{asr.get('processing_seconds', '—')} s. Speech recognition can make mistakes.")
        elif src == "user":
            st.markdown(ui.badge("Provided by user", "grey"), unsafe_allow_html=True)
        if asr.get("error"):
            st.error(f"Speech-to-text failed: {asr['error']}", icon=":material/error:")
        rk_hl = ((row.get("risk") or details.get("risk") or {}).get("highlights")) or []
        if row.get("transcript_text") and rk_hl:
            st.caption("Highlighted phrases triggered the rule engine.")
            st.markdown(f"<div class='vg-card'><div class='vg-tx'>"
                        f"{phishing_rules.highlight_html(row['transcript_text'], rk_hl)}</div></div>",
                        unsafe_allow_html=True)
        elif row.get("transcript_text"):
            st.text_area("Transcript used for Stage 2", row["transcript_text"], height=140,
                         disabled=True, key=f"{key}_tx")
        elif row.get("transcript_provided"):
            st.caption(f"A transcript of {row.get('transcript_chars')} characters was analysed, but "
                       "transcript storage is turned off in Settings.")
        else:
            st.caption("No transcript was provided.")

    st.markdown("##### Download report")
    d = st.columns(3)
    aid = row["analysis_id"]
    d[0].download_button("JSON report", reports.result_json(row), f"{aid}.json", "application/json",
                         icon=":material/data_object:", use_container_width=True, key=f"{key}_dj")
    d[1].download_button("CSV report", reports.result_csv(row), f"{aid}.csv", "text/csv",
                         icon=":material/table:", use_container_width=True, key=f"{key}_dc")
    cache = st.session_state.setdefault("pdf_cache", {})
    try:
        if aid not in cache:
            cache[aid] = reports.result_pdf(row)
        d[2].download_button("PDF report", cache[aid], f"{aid}.pdf", "application/pdf",
                             icon=":material/picture_as_pdf:", use_container_width=True, key=f"{key}_dp")
    except Exception as exc:  # noqa: BLE001
        d[2].caption(f"PDF unavailable: {str(exc).splitlines()[0][:80]}")

    if show_raw_json:
        with st.expander("Raw JSON"):
            st.json(reports.result_dict(row))

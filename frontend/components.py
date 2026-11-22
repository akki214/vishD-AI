"""Reusable UI building blocks (cards, badges, charts, states)."""
from __future__ import annotations

from html import escape

import plotly.graph_objects as go
import streamlit as st

from backend.inference import get_registry
from frontend import state, theme


def workspace_status() -> tuple[bool, str]:
    """Real readiness: PostgreSQL reachable + schema present + both models loaded."""
    try:
        db = state.db_status()
        if not db.get("ok"):
            return False, "PostgreSQL offline"
        if not db.get("schema_ready"):
            return False, "Database schema missing"
        down = [m["title"] for m in get_registry().status() if not m["loaded"]]
        if down:
            return False, "Model unavailable"
        return True, "Workspace Ready"
    except Exception:  # noqa: BLE001 - a status badge must never break a page
        return False, "Status unknown"


def status_badge_html() -> str:
    ok, text = workspace_status()
    return f'<span class="vd-status{"" if ok else " warn"}"><i></i>{escape(text)}</span>'


def page_header(title: str, subtitle: str = "", eyebrow: str | None = None) -> None:
    eyebrow = eyebrow or f"SECURITY OPERATIONS / {title.upper()}"
    st.markdown(
        f'<div class="vd-top"><div><div class="eyebrow">{escape(eyebrow)}</div><h1>{escape(title)}</h1>'
        f'<p>{escape(subtitle)}</p></div>{status_badge_html()}</div>', unsafe_allow_html=True)


_ICONS = {
    "voice": '<path d="M4 10v4M8 6v12M12 3v18M16 7v10M20 10v4"/>',
    "fraud": '<path d="M12 3 5 6v6c0 4.5 3 7.5 7 9 4-1.5 7-4.5 7-9V6l-7-3Z"/><path d="m9 12 2 2 4-4"/>',
    "ai": '<rect x="5" y="8" width="14" height="10" rx="3"/><path d="M12 4v4M9 13h.01M15 13h.01M9 21v-3M15 21v-3"/>',
    "secure": '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
}
_FEATURES = [("voice", "Voice Analysis"), ("fraud", "Fraud Detection"),
             ("ai", "AI vs Human Classification"), ("secure", "Secure Communication")]


def hero() -> None:
    wave = "".join(f'<span style="height:{h}px;animation-delay:{i * 0.08:.2f}s"></span>'
                   for i, h in enumerate([8, 14, 22, 12, 28, 18, 32, 20, 12, 26, 16, 30, 14, 22, 10, 18, 8, 14, 24, 10]))
    pills = "".join(f'<div class="vd-pill"><svg viewBox="0 0 24 24">{_ICONS[k]}</svg>{escape(t)}</div>'
                    for k, t in _FEATURES)
    st.markdown(
        f'<div class="vd-hero"><div class="vd-hero-art"><img alt="vishD-AI emblem" src="{theme.emblem_data_uri()}"></div>'
        f'<div class="vd-hero-copy"><div class="vd-wave">{wave}</div>'
        f'<div class="vd-wordmark">vishD-<span>AI</span></div>'
        f'<div class="vd-sub">AI VOICE AUTHENTICITY &amp; VOICE PHISHING DETECTION SYSTEM.</div>'
        f'<div class="vd-tag">DETECT • VERIFY • PROTECT</div><div class="vd-pills">{pills}</div></div></div>',
        unsafe_allow_html=True)


def kpi(label: str, value: str, sub: str = "", accent: str = theme.CYAN) -> None:
    st.markdown(f'<div class="vg-kpi" style="--accent:{accent}"><div class="l">{escape(label)}</div>'
                f'<div class="v">{escape(str(value))}</div><div class="s">{escape(sub)}</div></div>',
                unsafe_allow_html=True)


def badge(text: str, kind: str = "cyan") -> str:
    return f'<span class="vg-badge b-{kind}">{escape(text)}</span>'


def chip(label: str, ok: bool | None, detail: str = "") -> str:
    color = theme.GREEN if ok else (theme.MUTED if ok is None else theme.ROSE)
    d = f' <span style="color:{theme.MUTED}">· {escape(detail)}</span>' if detail else ""
    return (f'<span class="vg-chip"><span class="vg-dot" style="background:{color}"></span>'
            f'{escape(label)}{d}</span>')


def prob_bar(label: str, value: float | None, color: str) -> str:
    if value is None:
        return ""
    w = max(0.0, min(1.0, float(value))) * 100
    return (f'<div class="vg-prob"><div class="t"><span>{escape(label)}</span><b>{w:.1f}%</b></div>'
            f'<div class="bar"><i style="width:{w:.1f}%;background:{color}"></i></div></div>')


def kv_table(pairs: list[tuple[str, str]]) -> None:
    rows = "".join(f"<tr><td>{escape(str(k))}</td><td>{escape(str(v))}</td></tr>" for k, v in pairs)
    st.markdown(f'<table class="vg-kv">{rows}</table>', unsafe_allow_html=True)


def card(title: str, inner_html: str) -> None:
    st.markdown(f'<div class="vg-card"><h4>{escape(title)}</h4>{inner_html}</div>',
                unsafe_allow_html=True)


def empty_state(title: str, text: str) -> None:
    st.markdown(f'<div class="vg-empty"><b>{escape(title)}</b>{escape(text)}</div>',
                unsafe_allow_html=True)


def db_error_state(error: str | None) -> None:
    st.error("**PostgreSQL is not reachable.** The app cannot show saved data right now.",
             icon=":material/database_off:")
    st.code(error or "unknown error", language="text")
    st.markdown("**Fix:** check the `DB_*` values in `.env`, make sure the PostgreSQL service is "
                "running, then run `python -m database.init_db`. Details are on the "
                "**System Status** page.")


def style_fig(fig: go.Figure, height: int = 320) -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=10, r=10, t=30, b=10), paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)", font=dict(color=theme.TEXT, family="Inter, sans-serif"),
        legend=dict(orientation="h", y=-0.2, font=dict(color=theme.MUTED)),
        colorway=[theme.CYAN, theme.VIOLET, theme.TEAL, theme.ROSE, theme.AMBER])
    fig.update_xaxes(gridcolor="rgba(26,52,84,.6)", zerolinecolor=theme.BORDER, color=theme.MUTED)
    fig.update_yaxes(gridcolor="rgba(26,52,84,.6)", zerolinecolor=theme.BORDER, color=theme.MUTED)
    return fig


def donut(labels: list[str], values: list[int], colors: list[str], title: str) -> go.Figure:
    fig = go.Figure(go.Pie(labels=labels, values=values, hole=0.62, sort=False,
                           marker=dict(colors=colors, line=dict(color=theme.NAVY_950, width=2)),
                           textinfo="value+percent"))
    fig.update_layout(title=dict(text=title, font=dict(size=13, color=theme.MUTED)))
    return style_fig(fig, 300)


# ------------------------------------------------------------ analytics helpers
VOICE_BADGE = {"human": ("Human-like", "cyan"), "AI-generated": ("AI-generated-like", "violet")}
PHISH_BADGE = {"legitimate_like": ("Legitimate-like", "green"), "phishing_like": ("Phishing-like", "rose")}
STATUS_BADGE = {"success": "green", "partial": "amber", "failed": "rose"}


def voice_badge(label: str | None) -> str:
    text, kind = VOICE_BADGE.get(label or "", ("No prediction", "grey"))
    return badge(text, kind)


def phishing_badge(label: str | None, status: str | None = None) -> str:
    text, kind = PHISH_BADGE.get(label or "", ("Not run" if status != "failed" else "Failed", "grey"))
    return badge(text, kind)


def status_badge(status: str) -> str:
    return badge(status, STATUS_BADGE.get(status, "grey"))


def confusion_matrix_fig(cm: list[list[int]], labels: list[str], title: str) -> go.Figure:
    """Counts with row-normalised shading. Rows = actual, columns = predicted."""
    totals = [max(sum(r), 1) for r in cm]
    z = [[cm[i][j] / totals[i] for j in range(2)] for i in range(2)]
    text = [[f"{cm[i][j]:,}<br>{z[i][j]:.1%} of actual" for j in range(2)] for i in range(2)]
    fig = go.Figure(go.Heatmap(z=z, x=[f"Pred: {labels[0]}", f"Pred: {labels[1]}"],
                               y=[f"Actual: {labels[0]}", f"Actual: {labels[1]}"], text=text,
                               texttemplate="%{text}", zmin=0, zmax=1, showscale=False,
                               colorscale=[[0, theme.NAVY_700], [1, theme.CYAN]]))
    fig.update_layout(title=dict(text=title, font=dict(size=13, color=theme.MUTED)))
    fig.update_yaxes(autorange="reversed")
    return style_fig(fig, 320)


def metrics_bar_fig(series: dict[str, dict[str, float | None]], title: str) -> go.Figure:
    """Grouped bars. `series` maps a legend name (e.g. 'Test') to {metric: value or None}."""
    metrics = ["Accuracy", "Balanced accuracy", "Precision", "Recall", "F1-score"]
    colors = [theme.CYAN, theme.VIOLET]
    fig = go.Figure()
    for i, (name, vals) in enumerate(series.items()):
        ys = [vals.get(m) for m in metrics]
        fig.add_trace(go.Bar(x=metrics, y=ys, name=name, marker_color=colors[i % 2],
                             text=["n/a" if v is None else f"{v:.1%}" for v in ys], textposition="outside"))
    fig.update_layout(barmode="group", title=dict(text=title, font=dict(size=13, color=theme.MUTED)))
    fig.update_yaxes(range=[0, 1.12], tickformat=".0%")
    return style_fig(fig, 340)

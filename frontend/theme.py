"""vishD-AI visual identity: palette, logo, global CSS."""
from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

import streamlit as st

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
EMBLEM_FILE = ASSETS_DIR / "vishd_ai_logo.svg"

# Palette (shared with Plotly charts)
NAVY_950 = "#050d1a"
NAVY_900 = "#081427"
NAVY_800 = "#0a1830"
NAVY_700 = "#10233f"
BORDER = "#1a3454"
CYAN = "#22d3ee"
TEAL = "#14b8a6"
TEXT = "#e6f1ff"
MUTED = "#8aa4c4"
VIOLET = "#a78bfa"   # Stage 1 (voice) accent
ROSE = "#fb7185"     # Stage 2 phishing-like
AMBER = "#fbbf24"
GREEN = "#34d399"
BLUE = "#2f7bff"     # electric blue (gradient end)
TURQUOISE = "#2dd4bf"

LOGO_SVG = """
<svg width="{s}" height="{s}" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs><linearGradient id="vgg" x1="6" y1="4" x2="42" y2="44" gradientUnits="userSpaceOnUse">
    <stop stop-color="#22d3ee"/><stop offset="1" stop-color="#14b8a6"/></linearGradient></defs>
  <path d="M24 3 6 10v13c0 11 7.6 19.4 18 22 10.4-2.6 18-11 18-22V10L24 3Z"
        fill="#0a1f3d" stroke="url(#vgg)" stroke-width="2.4" stroke-linejoin="round"/>
  <path d="M15 22v4M19.5 18v12M24 13v22M28.5 17v14M33 21v6" stroke="url(#vgg)"
        stroke-width="2.6" stroke-linecap="round"/>
</svg>"""


def logo(size: int = 40) -> str:
    return LOGO_SVG.format(s=size)


@lru_cache(maxsize=1)
def emblem_data_uri() -> str:
    """The hero emblem as a data URI. Falls back to the small inline logo if the asset file is missing."""
    try:
        raw = EMBLEM_FILE.read_bytes()
    except OSError:
        raw = LOGO_SVG.format(s=240).encode("utf-8")
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")


CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
:root {{ --turq:{TURQUOISE}; --blue:{BLUE}; --cyan:{CYAN}; --teal:{TEAL}; --text:{TEXT}; --muted:{MUTED}; --card:{NAVY_800};
        --border:{BORDER}; --violet:{VIOLET}; --rose:{ROSE}; --amber:{AMBER}; --green:{GREEN}; }}
.stApp {{ background: radial-gradient(1200px 600px at 85% -10%, rgba(34,211,238,.10), transparent 60%),
                     radial-gradient(900px 500px at -10% 10%, rgba(20,184,166,.08), transparent 55%),
                     {NAVY_950}; }}
[data-testid="stHeader"] {{ background: transparent; }}
.block-container {{ padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1280px; }}
h1,h2,h3 {{ letter-spacing: -.01em; }}
[data-testid="stSidebar"] {{ background: linear-gradient(180deg,{NAVY_900},{NAVY_950});
                            border-right: 1px solid var(--border); }}
[data-testid="stSidebar"] .stButton > button {{ justify-content:flex-start; border:1px solid transparent;
    background: transparent; color: var(--text); border-radius: 10px; padding: .45rem .75rem; }}
[data-testid="stSidebar"] .stButton > button:hover {{ background: rgba(34,211,238,.08); border-color: var(--border); }}
[data-testid="stSidebar"] .stButton > button[kind="primary"] {{
    background: linear-gradient(90deg, rgba(34,211,238,.18), rgba(20,184,166,.10));
    border-color: rgba(34,211,238,.45); color: #fff; }}
.vg-brand {{ display:flex; align-items:center; gap:.7rem; padding:.2rem .2rem 1rem; }}
.vg-brand b {{ font-size:1.15rem; letter-spacing:.06em; color:#fff; }}
.vg-brand span {{ display:block; font-size:.68rem; color:var(--muted); letter-spacing:.14em; text-transform:uppercase; }}
.vg-hero {{ border:1px solid var(--border); border-radius:20px; padding:1.6rem 1.8rem; margin-bottom:1.2rem;
    background: linear-gradient(135deg, rgba(34,211,238,.10), rgba(20,184,166,.04) 55%, rgba(10,24,48,.8)); }}
.vg-hero h1 {{ margin:0 0 .25rem; font-size:2rem; }}
.vg-hero p {{ margin:0; color:var(--muted); max-width:760px; }}
.vg-pagehead h1 {{ margin:0; font-size:1.7rem; }}
.vg-pagehead p {{ margin:.2rem 0 1.1rem; color:var(--muted); }}
.vg-card {{ background: var(--card); border:1px solid var(--border); border-radius:16px; padding:1.1rem 1.2rem; height:100%; }}
.vg-card h4 {{ margin:0 0 .6rem; font-size:.78rem; letter-spacing:.12em; text-transform:uppercase; color:var(--muted); font-weight:600; }}
.vg-kpi {{ background: var(--card); border:1px solid var(--border); border-radius:16px; padding:1rem 1.15rem;
          position:relative; overflow:hidden; }}
.vg-kpi:before {{ content:""; position:absolute; left:0; top:0; bottom:0; width:3px; background:var(--accent,{CYAN}); }}
.vg-kpi .l {{ font-size:.72rem; letter-spacing:.12em; text-transform:uppercase; color:var(--muted); }}
.vg-kpi .v {{ font-size:1.9rem; font-weight:700; color:#fff; line-height:1.15; margin-top:.15rem; }}
.vg-kpi .s {{ font-size:.78rem; color:var(--muted); margin-top:.1rem; }}
.vg-badge {{ white-space:nowrap; display:inline-block; padding:.18rem .6rem; border-radius:999px; font-size:.72rem; font-weight:600;
            letter-spacing:.04em; border:1px solid; }}
.b-cyan {{ color:{CYAN}; border-color:rgba(34,211,238,.4); background:rgba(34,211,238,.10); }}
.b-green {{ color:{GREEN}; border-color:rgba(52,211,153,.4); background:rgba(52,211,153,.10); }}
.b-violet {{ color:{VIOLET}; border-color:rgba(167,139,250,.45); background:rgba(167,139,250,.12); }}
.b-rose {{ color:{ROSE}; border-color:rgba(251,113,133,.45); background:rgba(251,113,133,.12); }}
.b-amber {{ color:{AMBER}; border-color:rgba(251,191,36,.45); background:rgba(251,191,36,.12); }}
.b-grey {{ color:{MUTED}; border-color:rgba(138,164,196,.35); background:rgba(138,164,196,.08); }}
.vg-dot {{ display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:.45rem; }}
.vg-chip {{ display:inline-flex; align-items:center; border:1px solid var(--border); background:{NAVY_800};
           padding:.3rem .8rem; border-radius:999px; font-size:.8rem; margin:0 .45rem .45rem 0; }}
.vg-verdict {{ font-size:1.5rem; font-weight:700; color:#fff; margin:.1rem 0 .7rem; }}
.vg-prob {{ margin:.5rem 0; }}
.vg-prob .t {{ display:flex; justify-content:space-between; font-size:.82rem; color:var(--text); margin-bottom:.2rem; }}
.vg-prob .bar {{ height:9px; border-radius:6px; background:{NAVY_700}; overflow:hidden; }}
.vg-prob .bar i {{ display:block; height:100%; border-radius:6px; }}
.vg-note {{ font-size:.78rem; color:var(--muted); margin-top:.5rem; }}
.vg-empty {{ border:1px dashed var(--border); border-radius:16px; padding:2rem 1.5rem; text-align:center; color:var(--muted); }}
.vg-empty b {{ color:#fff; display:block; font-size:1.05rem; margin-bottom:.3rem; }}
.vg-flow {{ display:flex; flex-wrap:wrap; gap:.5rem; align-items:center; }}
.vg-flow .n {{ border:1px solid var(--border); background:{NAVY_800}; border-radius:12px; padding:.55rem .9rem; font-size:.85rem; }}
.vg-flow .a {{ color:{CYAN}; }}
.vg-kv {{ width:100%; border-collapse:collapse; font-size:.86rem; }}
.vg-kv td {{ padding:.38rem .2rem; border-bottom:1px solid rgba(26,52,84,.7); vertical-align:top; }}
.vg-kv td:first-child {{ color:var(--muted); width:42%; }}
.stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {{
    background: linear-gradient(90deg,{CYAN},{TEAL}); color:#02121f; border:0; font-weight:700; border-radius:10px; }}
.stButton > button, .stDownloadButton > button {{ border-radius:10px; }}
[data-testid="stDataFrame"] {{ border:1px solid var(--border); border-radius:12px; overflow:hidden; }}
[data-testid="stExpander"] {{ border:1px solid var(--border); border-radius:12px; background:{NAVY_800}; }}
.vg-th {{ font-size:.7rem; letter-spacing:.1em; text-transform:uppercase; color:var(--muted); font-weight:600; }}
.vg-rowline {{ border-top:1px solid rgba(26,52,84,.8); margin:.35rem 0 .6rem; }}
.vg-mono {{ font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:.78rem; color:var(--text); }}
.vg-sub {{ font-size:.76rem; color:var(--muted); }}
.vg-tx {{ font-size:.82rem; color:var(--text); line-height:1.35; }}
.vg-banner {{ border:1px solid rgba(251,191,36,.45); background:rgba(251,191,36,.08); color:{AMBER};
             border-radius:12px; padding:.55rem .9rem; font-size:.82rem; margin-bottom:.8rem; }}
[data-testid="stAudio"] audio, audio {{ width:100%; height:34px; }}
@media (max-width: 768px) {{
  .block-container {{ padding: 1rem .8rem 3rem; }}
  .vg-hero {{ padding:1.1rem; }} .vg-hero h1 {{ font-size:1.5rem; }}
  .vg-kpi .v {{ font-size:1.5rem; }}
}}

/* ================= vishD-AI redesign layer ================= */
html, body, .stApp, [data-testid="stSidebar"] button, .stMarkdown {{ font-family: 'Inter','Source Sans Pro',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif; }}
.stApp {{ background: radial-gradient(1100px 560px at 80% -12%, rgba(47,123,255,.12), transparent 60%),
                     radial-gradient(900px 500px at -10% 8%, rgba(45,212,191,.08), transparent 55%), #060e1d; }}
section[data-testid="stSidebar"] {{ background: linear-gradient(180deg,#0b1628,#08111f); border-right:1px solid #16263f; }}
section[data-testid="stSidebar"] > div {{ padding-top: .5rem; }}

/* sidebar brand */
.vd-brand {{ text-align:center; padding:1.1rem .4rem .2rem; }}
.vd-brand b {{ display:block; font-size:1.75rem; font-weight:800; letter-spacing:.01em; color:var(--turq,#2dd4bf); }}
.vd-brand span {{ display:block; margin-top:.9rem; font-size:.72rem; letter-spacing:.06em; color:#9db1cf; }}
.vd-navhead {{ font-size:.74rem; font-weight:800; letter-spacing:.2em; color:#2dd4bf; margin:1.6rem 0 .6rem .15rem; }}

/* sidebar nav buttons */
[data-testid="stSidebar"] .stButton > button {{ justify-content:center; text-align:center; min-height:3rem; width:100%;
    border:1px solid #223552; background:#101c31; color:#e6eefb; border-radius:12px; padding:.55rem .9rem;
    font-weight:500; transition: transform .15s ease, border-color .15s ease, background .15s ease, box-shadow .15s ease; }}
[data-testid="stSidebar"] .stButton > button > div {{ justify-content:center; }}
[data-testid="stSidebar"] .stButton > button:hover {{ background:#14253f; border-color:#2f7bff; transform:translateY(-1px);
    box-shadow:0 6px 18px rgba(47,123,255,.18); color:#fff; }}
[data-testid="stSidebar"] .stButton > button[kind="primary"],
[data-testid="stSidebar"] .stButton > button[data-testid="stBaseButton-primary"] {{
    background:linear-gradient(90deg,#1fb9b0 0%,#3b82f6 100%); border-color:rgba(255,255,255,.18); color:#fff; font-weight:600;
    box-shadow:0 8px 22px rgba(47,123,255,.28); }}
[data-testid="stSidebar"] .stButton {{ margin-bottom:.15rem; }}

/* page header */
.vd-top {{ display:flex; justify-content:space-between; align-items:flex-start; gap:1rem; flex-wrap:wrap; margin-bottom:1.1rem; }}
.vd-top .eyebrow {{ font-size:.74rem; font-weight:700; letter-spacing:.2em; color:#3a8f9c; text-transform:uppercase; }}
.vd-top h1 {{ margin:.5rem 0 .55rem; font-size:clamp(1.9rem,4.2vw,3rem); line-height:1.12; font-weight:800; letter-spacing:-.02em; color:#e8eefc; }}
.vd-top p {{ margin:0; max-width:620px; color:#8fa3c2; font-size:1.05rem; line-height:1.6; }}
.vd-status {{ display:inline-flex; align-items:center; gap:.5rem; padding:.45rem .95rem; border-radius:999px; font-size:.82rem;
    font-weight:700; white-space:nowrap; border:1px solid rgba(52,211,153,.45); background:rgba(52,211,153,.12); color:#5eead4; }}
.vd-status i {{ width:8px; height:8px; border-radius:50%; background:currentColor; box-shadow:0 0 8px currentColor; }}
.vd-status.warn {{ border-color:rgba(251,191,36,.5); background:rgba(251,191,36,.10); color:#fbbf24; }}

/* hero */
.vd-hero {{ display:flex; flex-wrap:wrap; align-items:center; justify-content:center; gap:1.4rem 2.2rem; margin:.4rem 0 1.4rem;
    padding:1.6rem 1.8rem; border:1px solid #17304f; border-radius:22px;
    background: radial-gradient(600px 260px at 25% 40%, rgba(34,211,238,.12), transparent 70%),
                linear-gradient(135deg, rgba(16,35,63,.85), rgba(7,16,32,.9)); }}
.vd-hero-art {{ flex:0 1 380px; min-width:240px; }}
.vd-hero-art img {{ width:100%; height:auto; display:block; filter:drop-shadow(0 0 22px rgba(34,211,238,.25)); }}
.vd-hero-copy {{ flex:1 1 360px; min-width:260px; text-align:center; }}
.vd-wave {{ display:flex; justify-content:center; align-items:center; gap:3px; height:34px; margin-bottom:.4rem; }}
.vd-wave span {{ width:3px; border-radius:2px; background:linear-gradient(180deg,#22d3ee,#2f7bff); animation: vdpulse 1.6s ease-in-out infinite; }}
@keyframes vdpulse {{ 0%,100% {{ transform:scaleY(.55); }} 50% {{ transform:scaleY(1); }} }}
.vd-wordmark {{ font-size:clamp(2.4rem,6vw,3.9rem); font-weight:800; letter-spacing:-.02em; color:#fff; line-height:1.05; text-shadow:0 0 28px rgba(34,211,238,.35); }}
.vd-wordmark span {{ color:#22d3ee; }}
.vd-sub {{ margin:.9rem auto 0; padding:.5rem .8rem; max-width:480px; font-size:.8rem; font-weight:700; letter-spacing:.14em; color:#d6ecff;
    border:1px solid #1f4d8a; border-radius:8px; background:rgba(8,24,52,.7); }}
.vd-tag {{ margin-top:.8rem; font-size:.82rem; font-weight:700; letter-spacing:.34em; color:#22d3ee; }}
.vd-pills {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(120px,1fr)); gap:.6rem; margin-top:1.1rem; }}
.vd-pill {{ display:flex; flex-direction:column; align-items:center; gap:.35rem; padding:.65rem .5rem; border-radius:14px; font-size:.74rem;
    font-weight:600; color:#cfe4ff; border:1px solid #1c3b66; background:rgba(10,28,58,.75); transition:transform .18s ease, border-color .18s ease, box-shadow .18s ease; }}
.vd-pill:hover {{ transform:translateY(-3px); border-color:#22d3ee; box-shadow:0 8px 20px rgba(34,211,238,.15); }}
.vd-pill svg {{ width:26px; height:26px; stroke:#22d3ee; fill:none; stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round; }}

/* cards: smooth hover everywhere */
.vg-kpi, .vg-card {{ transition: transform .18s ease, border-color .18s ease, box-shadow .18s ease; }}
.vg-kpi:hover, .vg-card:hover {{ transform:translateY(-2px); border-color:#2f7bff; box-shadow:0 10px 26px rgba(47,123,255,.14); }}
.vg-kpi, .vg-card, [data-testid="stExpander"] {{ background:#0c1a30; border-color:#1a3050; }}
.stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {{
    background:linear-gradient(90deg,#22d3ee,#2f7bff); color:#04101f; border:0; font-weight:700; border-radius:12px; transition:filter .15s ease, transform .15s ease; }}
.stButton > button[kind="primary"]:hover {{ filter:brightness(1.1); transform:translateY(-1px); }}
.stButton > button, .stDownloadButton > button {{ border-radius:12px; transition:all .15s ease; }}
[data-testid="stFileUploader"] section {{ border:1.5px dashed #25508a; border-radius:14px; background:rgba(12,26,48,.7); transition:border-color .18s ease; }}
[data-testid="stFileUploader"] section:hover {{ border-color:#22d3ee; }}

/* responsive */
@media (max-width: 992px) {{
  [data-testid="stHorizontalBlock"] {{ flex-wrap:wrap; gap:.8rem; }}
  [data-testid="stColumn"] {{ min-width:calc(50% - .8rem) !important; flex:1 1 calc(50% - .8rem) !important; }}
}}
@media (max-width: 640px) {{
  [data-testid="stColumn"] {{ min-width:100% !important; flex:1 1 100% !important; }}
  .vd-hero {{ padding:1.1rem; }} .vd-top p {{ font-size:.95rem; }}
  .vd-pills {{ grid-template-columns:repeat(2,1fr); }}
  .block-container {{ padding-left:.8rem; padding-right:.8rem; }}
}}
@media (prefers-reduced-motion: reduce) {{ .vd-wave span {{ animation:none; }} * {{ transition:none !important; }} }}
</style>
"""


def inject() -> None:
    st.markdown(CSS, unsafe_allow_html=True)

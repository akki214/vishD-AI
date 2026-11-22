"""Session-state helpers so navigation/workflow state survives Streamlit reruns."""
from __future__ import annotations

import streamlit as st

from backend import runtime_settings
from database import repository
from database.connection import check_connection, short_error

# Sidebar structure: (group heading, [(page name, material icon), ...])
NAV_GROUPS = [
    ("WORKSPACE", [
        ("Dashboard", ":material/dashboard:"),
        ("Combined Analysis", ":material/hub:"),
        ("Voice Analysis", ":material/graphic_eq:"),
        ("Phishing Detection", ":material/phishing:"),
        ("Batch Analysis", ":material/library_music:"),
        ("Results", ":material/fact_check:"),
        ("History", ":material/history:"),
    ]),
    ("INSIGHTS", [
        ("Analytics Dashboard", ":material/analytics:"),
        ("Threat Insights", ":material/insights:"),
        ("Model Center", ":material/memory:"),
    ]),
    ("SYSTEM", [
        ("About", ":material/info:"),
        ("Settings", ":material/settings:"),
        ("System Status", ":material/database:"),
        ("User Management", ":material/manage_accounts:"),
    ]),
]
PAGES = [item for _, items in NAV_GROUPS for item in items]

# Pages only administrators may open (hidden from the sidebar AND blocked in app.py).
ADMIN_ONLY_PAGES = frozenset({"Settings", "System Status", "User Management"})


def nav_groups_for(is_admin: bool) -> list:
    """The sidebar structure a user is allowed to see."""
    out = []
    for heading, items in NAV_GROUPS:
        visible = [i for i in items if is_admin or i[0] not in ADMIN_ONLY_PAGES]
        if visible:
            out.append((heading, visible))
    return out

# Old page names (used by bookmarks / older code) -> current page names.
ALIASES = {"Home": "Dashboard", "Analyze Audio": "Combined Analysis"}


def canonical(page: str) -> str:
    return ALIASES.get(page, page)


def init_state() -> None:
    st.session_state.setdefault("page", "Dashboard")
    st.session_state["page"] = canonical(st.session_state["page"])
    st.session_state.setdefault("last_result", None)
    st.session_state.setdefault("pdf_cache", {})
    st.session_state.setdefault("csv_export", None)


def goto(page: str) -> None:
    st.session_state["page"] = canonical(page)


def open_result(row: dict) -> None:
    st.session_state["last_result"] = row
    st.session_state["page"] = "Results"


@st.cache_data(ttl=5, show_spinner=False)
def db_status() -> dict:
    return check_connection()


def get_runtime() -> tuple[runtime_settings.RuntimeSettings, str | None]:
    if "rt" not in st.session_state:
        st.session_state["rt"], st.session_state["rt_error"] = runtime_settings.load()
    return st.session_state["rt"], st.session_state.get("rt_error")


def refresh_runtime() -> None:
    st.session_state.pop("rt", None)
    st.session_state.pop("rt_error", None)


def safe_db(fn, *args, default=None, **kwargs):
    """Run a DB call; return (value, error_message). Never raises into the UI."""
    try:
        return fn(*args, **kwargs), None
    except Exception as exc:  # noqa: BLE001
        return default, short_error(exc)


__all__ = ["PAGES", "NAV_GROUPS", "ADMIN_ONLY_PAGES", "nav_groups_for", "ALIASES", "canonical", "init_state", "goto", "open_result", "db_status",
           "get_runtime", "refresh_runtime", "safe_db", "repository"]

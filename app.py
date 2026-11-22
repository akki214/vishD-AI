
"""vishD-AI — run with:  streamlit run app.py"""
from __future__ import annotations

import logging

import streamlit as st

from config.settings import APP_NAME, APP_VERSION, get_settings

st.set_page_config(page_title=f"{APP_NAME} · Voice Security Command Center", page_icon="🛡️",
                   layout="wide", initial_sidebar_state="expanded")

from html import escape  # noqa: E402

from backend import maintenance  # noqa: E402
from frontend import auth, state, theme  # noqa: E402
from frontend import components as ui  # noqa: E402
from frontend.pages import (about, analytics, analyze, batch_analyze, history, home, insights,  # noqa: E402
                            model_center, results, settings, system_status, user_management)

logging.basicConfig(level=getattr(logging, get_settings().log_level.upper(), logging.INFO),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")

ROUTES = {
    "Dashboard": home.render, "Combined Analysis": analyze.render_combined, "Voice Analysis": analyze.render_voice,
    "Phishing Detection": analyze.render_phishing, "Batch Analysis": batch_analyze.render, "Results": results.render,
    "History": history.render, "Analytics Dashboard": analytics.render, "Threat Insights": insights.render, "Model Center": model_center.render,
    "About": about.render, "Settings": settings.render, "System Status": system_status.render,
    "User Management": user_management.render,
}


def _sidebar() -> None:
    with st.sidebar:
        st.markdown(f'<div class="vd-brand"><b>{APP_NAME}</b><span>DETECT • VERIFY • PROTECT</span></div>',
                    unsafe_allow_html=True)
        for heading, items in state.nav_groups_for(auth.is_admin()):
            st.markdown(f'<div class="vd-navhead">{heading}</div>', unsafe_allow_html=True)
            for name, icon in items:
                st.button(name, icon=icon, key=f"nav_{name}", use_container_width=True,
                          type="primary" if st.session_state["page"] == name else "secondary",
                          on_click=state.goto, args=(name,))
        st.divider()
        user = auth.current_user() or {}
        st.markdown(
            '<div style="padding:.2rem .1rem .6rem"><div style="font-size:.7rem;letter-spacing:.14em;color:#8aa4c4">'
            'SIGNED IN AS</div>'
            f'<div style="font-weight:700;color:#e6f1ff;font-size:1rem;margin-top:.15rem;word-break:break-word">'
            f'{escape(user.get("full_name", ""))}</div>'
            f'<div style="font-size:.78rem;color:#8aa4c4;word-break:break-all;margin-bottom:.4rem">'
            f'{escape(user.get("email", ""))}</div>'
            + ui.badge("Administrator" if auth.is_admin() else "User", "cyan" if auth.is_admin() else "grey")
            + "</div>", unsafe_allow_html=True)
        st.button("Sign out", icon=":material/logout:", on_click=auth.logout, use_container_width=True)
        db = state.db_status()
        st.markdown(ui.chip("Database", db["ok"], "online" if db["ok"] else "offline"), unsafe_allow_html=True)
        if get_settings().demo_mode:
            st.markdown(ui.badge("DEMO MODE ENABLED", "amber"), unsafe_allow_html=True)
        st.caption(f"{APP_NAME} v{APP_VERSION} · Experimental prototype. Not for sole use in financial or security decisions.")


def _startup_maintenance() -> None:
    """Apply retention settings once per browser session (only if the DB is reachable)."""
    if st.session_state.get("_maintenance_done"):
        return
    st.session_state["_maintenance_done"] = True
    if state.db_status()["schema_ready"]:
        rt, err = state.get_runtime()
        if not err:
            try:
                maintenance.run_retention(rt)
            except Exception as exc:  # noqa: BLE001
                logging.getLogger("vishguard").warning("Retention clean-up skipped: %s", exc)


def main() -> None:
    state.init_state()
    theme.inject()
    if not auth.gate():  # shows Login / Sign up until a valid account is signed in
        return
    _startup_maintenance()
    _sidebar()
    page = st.session_state["page"]
    if page in state.ADMIN_ONLY_PAGES and not auth.is_admin():  # server-side guard, not just a hidden button
        ui.page_header(page, "This area is limited to administrators.")
        st.warning("You do not have permission to open this page. Ask an administrator if you need access.",
                   icon=":material/lock:")
        return
    ROUTES.get(page, home.render)()


main()

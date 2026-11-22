"""Administrator-only page: list accounts, activate/deactivate, change role, unlock, reset password."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from backend import auth_service
from backend.utils import fmt_dt
from database import user_repository as users
from frontend import auth, state
from frontend import components as ui


def _guard() -> dict | None:
    try:
        return auth.require_admin()  # defence in depth: app.py already blocks non-admins
    except PermissionError:
        st.warning("You do not have permission to open this page.", icon=":material/lock:")
        return None


def _act(fn, *args, ok: str) -> None:
    try:
        fn(*args)
    except auth_service.AdminActionError as exc:
        st.error(str(exc), icon=":material/error:")
        return
    except Exception as exc:  # noqa: BLE001
        st.error(f"Could not complete the action: {exc.__class__.__name__}", icon=":material/error:")
        return
    st.toast(ok, icon=":material/check_circle:")
    st.rerun()


def render() -> None:
    ui.page_header("User Management", "Accounts, roles and access. Only administrators can see this page.")
    me = _guard()
    if me is None:
        return
    db = state.db_status()
    if not db["ok"]:
        ui.db_error_state(db["error"])
        return
    rows, err = state.safe_db(users.list_users, default=[])
    if err:
        st.error(err)
        return

    now = pd.Timestamp.now(tz="UTC")
    admins = sum(1 for r in rows if r["role"] == "admin" and r["is_active"])
    c = st.columns(4)
    with c[0]:
        ui.kpi("Accounts", f"{len(rows):,}", "registered users")
    with c[1]:
        ui.kpi("Administrators", f"{admins:,}", "active admin accounts")
    with c[2]:
        ui.kpi("Deactivated", f"{sum(1 for r in rows if not r['is_active']):,}", "cannot sign in")
    with c[3]:
        locked = sum(1 for r in rows if r["locked_until"] is not None and pd.Timestamp(r["locked_until"]) > now)
        ui.kpi("Locked now", f"{locked:,}", "too many failed attempts")
    st.write("")

    table = pd.DataFrame([{
        "ID": r["user_id"], "Name": r["full_name"], "Email": r["email"],
        "Role": "Administrator" if r["role"] == "admin" else "User",
        "Status": ("Locked" if r["locked_until"] is not None and pd.Timestamp(r["locked_until"]) > now
                   else "Active" if r["is_active"] else "Deactivated"),
        "Analyses": r["analyses"], "Last sign-in": fmt_dt(r["last_login_at"], False) if r["last_login_at"] else "—",
        "Created": fmt_dt(r["created_at"], False)} for r in rows])
    st.dataframe(table, hide_index=True, use_container_width=True)

    st.markdown("#### Manage an account")
    labels = {r["user_id"]: f"{r['full_name']} · {r['email']}" for r in rows}
    uid = st.selectbox("Account", list(labels), format_func=labels.get, key="um_pick")
    if uid is None:
        return
    target = next(r for r in rows if r["user_id"] == uid)
    mine = uid == me["user_id"]
    if mine:
        st.caption("This is your own account: you cannot deactivate it or remove its administrator role.")

    a = st.columns(3)
    if target["is_active"]:
        if a[0].button("Deactivate account", icon=":material/block:", disabled=mine, use_container_width=True,
                       key=f"um_off_{uid}"):
            _act(auth_service.admin_set_active, me["user_id"], uid, False, ok="Account deactivated")
    elif a[0].button("Activate account", icon=":material/check_circle:", type="primary",
                     use_container_width=True, key=f"um_on_{uid}"):
        _act(auth_service.admin_set_active, me["user_id"], uid, True, ok="Account activated")
    new_role = "user" if target["role"] == "admin" else "admin"
    if a[1].button("Make normal user" if new_role == "user" else "Make administrator",
                   icon=":material/person:" if new_role == "user" else ":material/admin_panel_settings:",
                   disabled=mine, use_container_width=True, key=f"um_role_{uid}"):
        _act(auth_service.admin_set_role, me["user_id"], uid, new_role, ok="Role updated")
    if a[2].button("Clear failed-login lock", icon=":material/lock_open:", use_container_width=True,
                   key=f"um_unlock_{uid}"):
        _act(auth_service.admin_unlock, me["user_id"], uid, ok="Lock cleared")

    with st.expander("Reset password"):
        st.caption("Sets a new password and signs the user out everywhere. Share it with them securely "
                   "and ask them to keep it private.")
        with st.form(f"um_pw_{uid}", clear_on_submit=True):
            pw = st.text_input("New password", type="password", max_chars=256)
            if st.form_submit_button("Set new password", type="primary"):
                try:
                    auth_service.admin_reset_password(me["user_id"], uid, pw)
                    st.success("Password updated.", icon=":material/check_circle:")
                except auth_service.AdminActionError as exc:
                    st.error(str(exc), icon=":material/error:")
    st.caption("Accounts are never deleted here: deactivate instead, so the user's analyses stay attributed.")

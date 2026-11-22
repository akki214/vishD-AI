"""Login, sign-up and session handling for the Streamlit app (accounts live in PostgreSQL).

* Pages: Login and Sign up (shown whenever nobody is signed in), styled like the rest of vishD-AI.
* Session: the signed-in user is kept in ``st.session_state["auth_user"]`` and re-checked against the
  database every 30 seconds, so a deactivated account or a changed role takes effect quickly.
* Roles: "admin" and "user". Sign-up can only create "user" (see backend/auth_service.py).
* Data scoping: pages call ``scoped(filters)`` / ``scope_user_id()`` so a normal user only ever queries
  their own records, while administrators see everything.
* "Remember me": a random 256-bit token is stored hashed in PostgreSQL and (as a cookie) in the browser.
  Streamlit cannot set HttpOnly cookies, so the cookie is readable by page scripts. It is therefore
  optional (off by default), limited in lifetime, revoked on sign-out and when the account is deactivated.
* Public API kept from the old password gate: ``mode()``, ``role()``, ``is_admin()``, ``logout()``, ``gate()``.
"""
from __future__ import annotations

import json
import time
from html import escape

import streamlit as st

from backend import auth_service
from config.settings import APP_NAME, auth_settings
from database import user_repository as users
from database.connection import short_error
from frontend import state, theme

SESSION_USER = "auth_user"
COOKIE_NAME = "vishd_remember"
RECHECK_SECONDS = 30


# ------------------------------------------------------------ who is signed in
def mode() -> str:
    """Kept for older code: authentication is now always on."""
    return "login"


def current_user() -> dict | None:
    return st.session_state.get(SESSION_USER)


def is_authenticated() -> bool:
    return current_user() is not None


def role() -> str:
    u = current_user()
    return u["role"] if u else ""


def is_admin() -> bool:
    return role() == "admin"


def user_id() -> int | None:
    """The signed-in account's id (used as the OWNER of new analyses)."""
    u = current_user()
    return int(u["user_id"]) if u else None


def require_user() -> dict:
    u = current_user()
    if not u:
        raise PermissionError("Sign in required.")
    return u


def require_admin() -> dict:
    u = require_user()
    if u["role"] != "admin":
        raise PermissionError("Administrator access required.")
    return u


def scope_user_id() -> int | None:
    """None for administrators (see everything), the user's own id for normal users.
    Raises if nobody is signed in, so a data query can never run unscoped by accident."""
    u = require_user()
    return None if u["role"] == "admin" else int(u["user_id"])


def scoped(filters: dict | None = None) -> dict:
    """Copy of `filters` limited to the current user's records (admins: unrestricted).
    Any user_id already in `filters` is overwritten, so it cannot be spoofed."""
    f = dict(filters or {})
    uid = scope_user_id()
    if uid is None:
        f.pop("user_id", None)
    else:
        f["user_id"] = uid
    return f


# --------------------------------------------------------------- cookie plumbing
def _cookie_token() -> str | None:
    try:
        return st.context.cookies.get(COOKIE_NAME)
    except Exception:  # noqa: BLE001 - older Streamlit / no request context
        return None


def _cookie_js(value: str, max_age: int) -> None:
    secure = "; Secure" if auth_settings().cookie_secure else ""
    cookie = f"{COOKIE_NAME}={value}; max-age={max_age}; path=/; SameSite=Strict{secure}"
    html = ("<script>(function(){try{var d=(window.parent||window).document;"
            f"d.cookie={json.dumps(cookie)};}}catch(e){{}}}})();</script>")
    try:
        import streamlit.components.v1 as components

        components.html(html, height=0)
    except Exception:  # noqa: BLE001 - a missing cookie only means "remember me" will not persist
        pass


def _flush_cookie_ops() -> None:
    """Emit the pending set/clear cookie scripts (an invisible, zero-height frame)."""
    token = st.session_state.get("_remember_token")
    if token:
        _cookie_js(token, auth_settings().remember_days * 86400)
    elif st.session_state.get("_cookie_clear"):
        _cookie_js("", 0)


# -------------------------------------------------------------- session control
def _start_session(user: dict, remember: bool) -> None:
    """Begin a fresh session for `user` (drops any state left by an earlier user in this tab)."""
    for k in list(st.session_state.keys()):
        try:
            del st.session_state[k]
        except Exception:  # noqa: BLE001
            pass
    st.session_state[SESSION_USER] = user
    st.session_state["_auth_checked"] = time.time()
    if remember:
        try:
            st.session_state["_remember_token"] = auth_service.issue_remember_token(user["user_id"])
        except Exception:  # noqa: BLE001
            st.session_state["_cookie_clear"] = True
    else:
        st.session_state["_cookie_clear"] = True  # remove an older cookie, if any


def _end_session(notice: tuple[str, str] | None = None) -> None:
    for token in {st.session_state.get("_remember_token"), _cookie_token()}:
        try:
            auth_service.revoke_token(token)
        except Exception:  # noqa: BLE001
            pass
    for k in list(st.session_state.keys()):  # also drops last_result, caches, uploads of this user
        try:
            del st.session_state[k]
        except Exception:  # noqa: BLE001
            pass
    st.session_state["_cookie_clear"] = True
    st.session_state["auth_view"] = "login"
    if notice:
        st.session_state["auth_notice"] = notice


def logout() -> None:
    """Sign out (usable as an on_click callback)."""
    _end_session(("success", "You have been signed out."))


def _session_ok() -> bool:
    """True if a user is signed in and still allowed to be. Re-validates periodically."""
    u = current_user()
    if not u:
        return False
    if time.time() - st.session_state.get("_auth_checked", 0) < RECHECK_SECONDS:
        return True
    try:
        fresh = auth_service.refresh_user(u["user_id"])
    except Exception:  # noqa: BLE001 - database down: keep the session, try again later
        st.session_state["_auth_checked"] = time.time()
        return True
    if fresh is None:
        _end_session(("error", "Your account is no longer active. Please contact an administrator."))
        return False
    st.session_state[SESSION_USER] = fresh  # picks up role / name changes
    st.session_state["_auth_checked"] = time.time()
    return True


def _auto_login() -> bool:
    token = _cookie_token()
    if not token:
        return False
    try:
        user = auth_service.user_from_token(token)
    except Exception:  # noqa: BLE001
        return False
    if not user:
        return False
    _start_session(user, remember=False)
    state.init_state()  # _start_session wiped the session; restore the defaults the rest of this run needs
    st.session_state["_remember_token"] = token  # keep refreshing the same cookie
    st.session_state.pop("_cookie_clear", None)
    return True


# ------------------------------------------------------------------------ styling
_AUTH_CSS = """
<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"] { display:none !important; }
.block-container { max-width: 520px !important; padding-top: 4vh !important; }
.va-brand { text-align:center; margin: 0 0 1.1rem; }
.va-brand img { width: 92px; height: 92px; filter: drop-shadow(0 0 20px rgba(34,211,238,.35)); }
.va-brand .n { font-size: 2.1rem; font-weight: 800; letter-spacing: -.01em; color:#fff; line-height:1.1; margin-top:.2rem; }
.va-brand .n span { color:#22d3ee; }
.va-brand .t { margin-top:.35rem; font-size:.7rem; font-weight:700; letter-spacing:.22em; color:#3a8f9c; text-transform:uppercase; }
.va-title { text-align:center; margin: .4rem 0 1rem; }
.va-title h2 { margin:0; font-size:1.5rem; font-weight:700; color:#e8eefc; }
.va-title p { margin:.3rem 0 0; color:#8fa3c2; font-size:.92rem; }
[data-testid="stForm"] { background: linear-gradient(160deg, rgba(16,35,63,.85), rgba(8,20,39,.92));
    border:1px solid #1a3454 !important; border-radius:20px; padding: 1.4rem 1.5rem 1.2rem;
    box-shadow: 0 18px 50px rgba(0,0,0,.35), 0 0 0 1px rgba(34,211,238,.04) inset; }
[data-testid="stForm"] input { background:#0b1930 !important; border-radius:10px; }
[data-testid="stForm"] [data-baseweb="input"] { border-radius:10px; border-color:#1f3a63 !important; background:#0b1930; }
[data-testid="stForm"] [data-baseweb="input"]:focus-within { border-color:#22d3ee !important; box-shadow:0 0 0 1px #22d3ee; }
[data-testid="stForm"] label p { font-size:.82rem; font-weight:600; color:#b8c9e4; }
[data-testid="stFormSubmitButton"] button { min-height:2.9rem; font-size:1rem; }
.va-rules { font-size:.76rem; color:#8fa3c2; margin:-.2rem 0 .6rem; line-height:1.5; }
.va-switch { text-align:center; color:#8fa3c2; font-size:.9rem; margin:1.1rem 0 .3rem; }
.va-foot { text-align:center; color:#5d7396; font-size:.72rem; margin-top:1.6rem; }
@media (max-width: 640px) { .block-container { padding: 1.2rem .8rem 2rem !important; }
    [data-testid="stForm"] { padding: 1.1rem 1rem; } .va-brand .n { font-size:1.7rem; } }
</style>
"""


def _brand(title: str, subtitle: str) -> None:
    st.markdown(_AUTH_CSS, unsafe_allow_html=True)
    st.markdown(
        f'<div class="va-brand"><img alt="{escape(APP_NAME)} logo" src="{theme.emblem_data_uri()}"/>'
        f'<div class="n">vish<span>D</span>-AI</div>'
        f'<div class="t">AI-based voice phishing detection</div></div>'
        f'<div class="va-title"><h2>{escape(title)}</h2><p>{escape(subtitle)}</p></div>',
        unsafe_allow_html=True)


def _notice() -> None:
    n = st.session_state.pop("auth_notice", None)
    if n:
        kind, msg = n
        {"success": st.success, "error": st.error, "info": st.info}.get(kind, st.info)(
            msg, icon={"success": ":material/check_circle:", "error": ":material/error:"}.get(kind, ":material/info:"))


def _set_view(view: str) -> None:
    st.session_state["auth_view"] = view


# ------------------------------------------------------------------------- views
def _ensure_users_table() -> str | None:
    """Create the accounts tables on first start (idempotent). Returns an error message or None."""
    if st.session_state.get("_users_ready"):
        return None
    try:
        if not users.users_table_exists():
            from database.init_db import init_schema

            init_schema()
        st.session_state["_users_ready"] = True
        return None
    except Exception as exc:  # noqa: BLE001
        return short_error(exc)


def _login_view() -> None:
    _brand("Welcome back", "Sign in to your voice-security workspace.")
    _notice()
    with st.form("login_form", clear_on_submit=False):
        email = st.text_input("Email Address", value=st.session_state.get("login_prefill", ""),
                              placeholder="you@example.com", max_chars=254)
        password = st.text_input("Password", type="password", placeholder="Your password", max_chars=256)
        remember = st.checkbox(f"Remember me for {auth_settings().remember_days} days",
                               help="Keeps you signed in on this browser. Tick it only on your own device.")
        go = st.form_submit_button("Sign In", type="primary", use_container_width=True)
    if go:
        fails = st.session_state.get("login_fails", 0)
        time.sleep(min(2.0, 0.4 * fails))  # slows down guessing from one browser session
        res = auth_service.authenticate(email, password)
        if res.status == "ok":
            _start_session(res.user, remember)
            st.rerun()
        st.session_state["login_fails"] = fails + 1
        st.error(res.message, icon=":material/lock:" if res.status in ("locked", "inactive") else ":material/error:")
    st.markdown('<div class="va-switch">Don\'t have an account?</div>', unsafe_allow_html=True)
    st.button("Create Account", use_container_width=True, key="goto_signup", on_click=_set_view, args=("signup",))


def _signup_view() -> None:
    min_len = auth_settings().min_password_length
    _brand("Create your account", "Register to analyse calls and keep your own history.")
    with st.form("signup_form", clear_on_submit=False):
        name = st.text_input("Full Name", placeholder="Your full name", max_chars=100)
        email = st.text_input("Email Address", placeholder="you@example.com", max_chars=254)
        password = st.text_input("Password", type="password", placeholder="Create a strong password", max_chars=256)
        st.markdown(f'<div class="va-rules">At least {min_len} characters with an uppercase letter, a lowercase '
                    'letter, a number and a special character. No spaces.</div>', unsafe_allow_html=True)
        confirm = st.text_input("Confirm Password", type="password", placeholder="Repeat your password",
                                max_chars=256)
        go = st.form_submit_button("Create Account", type="primary", use_container_width=True)
    if go:
        try:
            res = auth_service.register_user(name, email, password, confirm)
        except Exception as exc:  # noqa: BLE001
            st.error("We could not create the account right now. Check that PostgreSQL is running and try again.",
                     icon=":material/error:")
            st.caption(short_error(exc))
            res = None
        if res is not None and res.ok:
            st.session_state["auth_view"] = "login"
            st.session_state["login_prefill"] = auth_service.normalize_email(email)
            st.session_state["auth_notice"] = ("success", "Account created successfully. Please sign in.")
            st.rerun()
        elif res is not None:
            for msg in res.errors.values():
                st.error(msg, icon=":material/error:")
    st.markdown('<div class="va-switch">Already have an account?</div>', unsafe_allow_html=True)
    st.button("Sign In", use_container_width=True, key="goto_login", on_click=_set_view, args=("login",))


def _render_auth_pages() -> None:
    db = state.db_status()
    if not db["ok"]:
        _brand("Sign in unavailable", "The database could not be reached.")
        st.error(f"PostgreSQL is not reachable: {db['error']}. Start PostgreSQL, check the DB_* values in `.env` "
                 "and reload this page.", icon=":material/database_off:")
        _flush_cookie_ops()
        return
    err = _ensure_users_table()
    if err:
        _brand("Database setup needed", "The accounts tables could not be created automatically.")
        st.error(f"{err}", icon=":material/error:")
        st.code("python -m database.init_db", language="powershell")
        return
    (_signup_view if st.session_state.get("auth_view") == "signup" else _login_view)()
    st.markdown(f'<div class="va-foot">{escape(APP_NAME)} · Experimental prototype. '
                'Voice recordings and transcripts are private to each account.</div>', unsafe_allow_html=True)
    _flush_cookie_ops()


def gate() -> bool:
    """Show Login / Sign up unless a valid user is signed in. True = the app may be rendered."""
    if _session_ok():
        _flush_cookie_ops()
        return True
    if not is_authenticated() and _auto_login():
        return True
    _render_auth_pages()
    return False

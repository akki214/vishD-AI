"""SQL for user accounts and "remember me" sessions. Every value is a bound parameter."""
from __future__ import annotations

from sqlalchemy import text

from database.connection import get_engine, transaction

PUBLIC_COLUMNS = ("user_id, full_name, email, role, is_active, failed_login_attempts, locked_until, "
                  "last_login_at, created_at, updated_at")


def _one(result) -> dict | None:
    row = result.mappings().first()
    return dict(row) if row else None


# ------------------------------------------------------------------- reads
def users_table_exists() -> bool:
    with get_engine().connect() as conn:
        return bool(conn.execute(text("SELECT to_regclass('public.users') IS NOT NULL")).scalar_one())


def get_by_email(email: str) -> dict | None:
    """Includes password_hash. Only auth_service may call this."""
    with get_engine().connect() as conn:
        return _one(conn.execute(
            text(f"SELECT {PUBLIC_COLUMNS}, password_hash FROM users WHERE email = :e"), {"e": email}))


def get_by_id(user_id: int) -> dict | None:
    with get_engine().connect() as conn:
        return _one(conn.execute(text(f"SELECT {PUBLIC_COLUMNS} FROM users WHERE user_id = :i"),
                                 {"i": int(user_id)}))


def count_users() -> int:
    with get_engine().connect() as conn:
        return int(conn.execute(text("SELECT count(*) FROM users")).scalar_one())


def count_active_admins() -> int:
    with get_engine().connect() as conn:
        return int(conn.execute(text("SELECT count(*) FROM users WHERE role = 'admin' AND is_active")).scalar_one())


def list_users() -> list[dict]:
    """All accounts with how many analyses each one owns (for the admin page)."""
    with get_engine().connect() as conn:
        rows = conn.execute(text(f"""
            SELECT u.user_id, u.full_name, u.email, u.role, u.is_active, u.failed_login_attempts,
                   u.locked_until, u.last_login_at, u.created_at,
                   (SELECT count(*) FROM prediction_history h WHERE h.user_id = u.user_id) AS analyses
            FROM users u ORDER BY u.created_at, u.user_id""")).mappings().all()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ writes
def create_user(full_name: str, email: str, password_hash: str, role: str = "user") -> int | None:
    """Insert an account. Returns the new user_id, or None when the e-mail is already registered
    (decided atomically by the UNIQUE constraint, so two simultaneous sign-ups cannot both win)."""
    with transaction() as conn:
        row = conn.execute(
            text("""INSERT INTO users (full_name, email, password_hash, role)
                    VALUES (:n, :e, :p, :r) ON CONFLICT (email) DO NOTHING RETURNING user_id"""),
            {"n": full_name, "e": email, "p": password_hash, "r": role}).first()
    return int(row[0]) if row else None


def record_failed_login(user_id: int, max_attempts: int, lock_minutes: int) -> dict:
    """Count one wrong password. Locks the account once `max_attempts` is reached."""
    with transaction() as conn:
        row = conn.execute(
            text("""UPDATE users SET
                        failed_login_attempts = failed_login_attempts + 1,
                        locked_until = CASE WHEN failed_login_attempts + 1 >= :mx
                                            THEN now() + make_interval(mins => CAST(:m AS integer))
                                            ELSE locked_until END,
                        updated_at = now()
                    WHERE user_id = :i
                    RETURNING failed_login_attempts, locked_until"""),
            {"i": int(user_id), "mx": int(max_attempts), "m": int(lock_minutes)}).mappings().first()
    return dict(row) if row else {"failed_login_attempts": 0, "locked_until": None}


def clear_lock(user_id: int) -> None:
    with transaction() as conn:
        conn.execute(text("UPDATE users SET failed_login_attempts = 0, locked_until = NULL, updated_at = now() "
                          "WHERE user_id = :i"), {"i": int(user_id)})


def record_successful_login(user_id: int) -> None:
    with transaction() as conn:
        conn.execute(text("""UPDATE users SET failed_login_attempts = 0, locked_until = NULL,
                                    last_login_at = now(), updated_at = now() WHERE user_id = :i"""),
                     {"i": int(user_id)})


def set_password_hash(user_id: int, password_hash: str, revoke_sessions: bool = False) -> bool:
    with transaction() as conn:
        n = conn.execute(text("UPDATE users SET password_hash = :p, updated_at = now() WHERE user_id = :i"),
                         {"p": password_hash, "i": int(user_id)}).rowcount
        if revoke_sessions:
            conn.execute(text("DELETE FROM auth_sessions WHERE user_id = :i"), {"i": int(user_id)})
    return n > 0


def _other_active_admins(conn, user_id: int) -> int:
    rows = conn.execute(text("SELECT user_id FROM users WHERE role = 'admin' AND is_active AND user_id <> :i "
                             "FOR UPDATE"), {"i": int(user_id)}).all()
    return len(rows)


def set_active(user_id: int, active: bool) -> str:
    """'ok' | 'not_found' | 'last_admin' (the last active administrator cannot be deactivated)."""
    with transaction() as conn:
        cur = conn.execute(text("SELECT role, is_active FROM users WHERE user_id = :i FOR UPDATE"),
                           {"i": int(user_id)}).first()
        if not cur:
            return "not_found"
        if not active and cur[0] == "admin" and cur[1] and _other_active_admins(conn, user_id) == 0:
            return "last_admin"
        conn.execute(text("UPDATE users SET is_active = :a, updated_at = now() WHERE user_id = :i"),
                     {"a": bool(active), "i": int(user_id)})
        if not active:  # a deactivated user must not be able to resume through a remember-me cookie
            conn.execute(text("DELETE FROM auth_sessions WHERE user_id = :i"), {"i": int(user_id)})
    return "ok"


def set_role(user_id: int, role: str) -> str:
    """'ok' | 'not_found' | 'last_admin' (the last active administrator cannot be demoted)."""
    if role not in ("admin", "user"):
        raise ValueError("role must be 'admin' or 'user'")
    with transaction() as conn:
        cur = conn.execute(text("SELECT role, is_active FROM users WHERE user_id = :i FOR UPDATE"),
                           {"i": int(user_id)}).first()
        if not cur:
            return "not_found"
        if role == "user" and cur[0] == "admin" and cur[1] and _other_active_admins(conn, user_id) == 0:
            return "last_admin"
        conn.execute(text("UPDATE users SET role = :r, updated_at = now() WHERE user_id = :i"),
                     {"r": role, "i": int(user_id)})
    return "ok"


def claim_legacy_records(user_id: int) -> dict:
    """Give every analysis that has no owner (recorded before accounts existed) to `user_id`."""
    with transaction() as conn:
        a = conn.execute(text("UPDATE analysis_results SET user_id = :i WHERE user_id IS NULL"),
                         {"i": int(user_id)}).rowcount
        b = conn.execute(text("UPDATE prediction_history SET user_id = :i WHERE user_id IS NULL"),
                         {"i": int(user_id)}).rowcount
    return {"analysis_results": a, "prediction_history": b}


# ---------------------------------------------------- remember-me sessions
def create_session(user_id: int, token_hash: str, days: int) -> None:
    with transaction() as conn:
        conn.execute(text("DELETE FROM auth_sessions WHERE expires_at < now()"))  # housekeeping
        conn.execute(
            text("""INSERT INTO auth_sessions (user_id, token_hash, expires_at)
                    VALUES (:u, :h, now() + make_interval(days => CAST(:d AS integer)))"""),
            {"u": int(user_id), "h": token_hash, "d": int(days)})


def get_user_for_session(token_hash: str) -> dict | None:
    """The ACTIVE user owning an unexpired token, or None. Touches last_used_at."""
    with transaction() as conn:
        row = _one(conn.execute(
            text("""SELECT u.user_id, u.full_name, u.email, u.role, u.is_active, u.failed_login_attempts,
                           u.locked_until, u.last_login_at, u.created_at, u.updated_at
                    FROM auth_sessions s JOIN users u ON u.user_id = s.user_id
                    WHERE s.token_hash = :h AND s.expires_at > now() AND u.is_active"""), {"h": token_hash}))
        if row:
            conn.execute(text("UPDATE auth_sessions SET last_used_at = now() WHERE token_hash = :h"),
                         {"h": token_hash})
    return row


def delete_session(token_hash: str) -> None:
    with transaction() as conn:
        conn.execute(text("DELETE FROM auth_sessions WHERE token_hash = :h"), {"h": token_hash})


def delete_user_sessions(user_id: int) -> None:
    with transaction() as conn:
        conn.execute(text("DELETE FROM auth_sessions WHERE user_id = :i"), {"i": int(user_id)})


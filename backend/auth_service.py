"""Accounts: validation, password hashing, registration, login (with lock-out), remember-me tokens and
admin account management. No Streamlit code here, so it is usable from the UI, the CLI and tests.

Security notes
* Passwords are hashed with scrypt (memory-hard, standard library) and a random 16-byte salt per password.
  The stored string carries its own parameters, so they can be raised later and old hashes still verify.
* Plain-text passwords are never stored, logged or returned.
* Wrong-password and unknown-e-mail answers are identical and take similar time.
* An account locks for a few minutes after repeated wrong passwords.
* The only way to become an administrator is `database/create_admin.py` or an existing administrator
  promoting someone on the User Management page. Sign-up always creates role "user".
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone

from config.settings import auth_settings
from database import user_repository as users

log = logging.getLogger("vishguard.auth")

ROLES = ("admin", "user")

# scrypt parameters (N=2**15, r=8, p=1 -> ~32 MiB, roughly 0.1 s per hash)
_N, _R, _P, _SALT_BYTES, _KEY_BYTES = 2 ** 15, 8, 1, 16, 32
_MAXMEM = 128 * 1024 * 1024

EMAIL_MAX = 254
NAME_MIN, NAME_MAX = 2, 100
PASSWORD_MAX = 128

_EMAIL_RE = re.compile(
    r"^(?=.{1,64}@)[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")

_COMMON_PASSWORDS = {
    "password", "password1", "password123", "passw0rd", "qwerty123", "qwertyuiop", "letmein123", "welcome123",
    "admin123", "administrator", "iloveyou123", "12345678", "123456789", "1234567890", "abc12345", "changeme",
    "changeme123", "vishdai", "vishguard", "india123", "football123", "monkey123", "dragon123", "master123"}


# ------------------------------------------------------------ validation
def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


def clean_name(name: str | None) -> str:
    """Drop control characters and collapse runs of whitespace."""
    cleaned = "".join(ch for ch in (name or "") if unicodedata.category(ch)[0] != "C" or ch in " \t")
    return re.sub(r"\s+", " ", cleaned).strip()


def validate_email(email: str) -> str | None:
    """Error message, or None if the (already normalised) address looks valid."""
    if not email:
        return "Enter your email address."
    if len(email) > EMAIL_MAX or not _EMAIL_RE.match(email):
        return "Enter a valid email address, for example name@example.com."
    return None


def validate_full_name(name: str) -> str | None:
    if not name:
        return "Enter your full name."
    if not (NAME_MIN <= len(name) <= NAME_MAX):
        return f"Full name must be {NAME_MIN}-{NAME_MAX} characters."
    # letters and combining marks of any script (Hindi vowel signs are marks), plus space . ' -
    if not all(unicodedata.category(c)[0] in ("L", "M") or c in " .'-" for c in name):
        return "Full name may only contain letters, spaces, apostrophes, dots and hyphens."
    if sum(1 for c in name if unicodedata.category(c)[0] == "L") < 2:
        return "Enter your full name."
    return None


def password_problems(password: str, email: str = "", full_name: str = "") -> list[str]:
    """Every rule the password still breaks (empty list = strong enough)."""
    cfg = auth_settings()
    p = password or ""
    out: list[str] = []
    if len(p) < cfg.min_password_length:
        out.append(f"at least {cfg.min_password_length} characters")
    if len(p) > PASSWORD_MAX:
        out.append(f"at most {PASSWORD_MAX} characters")
    if not re.search(r"[a-z]", p):
        out.append("a lowercase letter")
    if not re.search(r"[A-Z]", p):
        out.append("an uppercase letter")
    if not re.search(r"\d", p):
        out.append("a number")
    if not re.search(r"[^A-Za-z0-9\s]", p):
        out.append("a special character (e.g. ! @ # $ %)")
    if re.search(r"\s", p):
        out.append("no spaces")
    low = p.lower()
    if low in _COMMON_PASSWORDS or "password" in low:
        out.append("not a common password")
    local = normalize_email(email).split("@")[0]
    if len(local) >= 4 and local in low:
        out.append("must not contain your email name")
    if len(p) >= 1:
        for token in re.split(r"\s+", clean_name(full_name).lower()):
            if len(token) >= 4 and token in low:
                out.append("must not contain your name")
                break
    return out


def password_error(password: str, email: str = "", full_name: str = "") -> str | None:
    probs = password_problems(password, email, full_name)
    return ("Password is too weak. It needs: " + ", ".join(probs) + ".") if probs else None


# ---------------------------------------------------------------- hashing
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=_KEY_BYTES)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"scrypt${_N}${_R}${_P}${b64(salt)}${b64(key)}"


def _parse(stored: str):
    scheme, n, r, p, salt, key = stored.split("$")
    if scheme != "scrypt":
        raise ValueError("unknown scheme")
    return int(n), int(r), int(p), base64.b64decode(salt), base64.b64decode(key)


def verify_password(password: str, stored: str) -> bool:
    try:
        n, r, p, salt, key = _parse(stored)
        cand = hashlib.scrypt((password or "").encode("utf-8"), salt=salt, n=n, r=r, p=p,
                              maxmem=_MAXMEM, dklen=len(key))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(cand, key)


def needs_rehash(stored: str) -> bool:
    try:
        n, r, p, _, key = _parse(stored)
    except (ValueError, TypeError):
        return True
    return (n, r, p, len(key)) != (_N, _R, _P, _KEY_BYTES)


_dummy_hash: str | None = None


def _burn_time(password: str) -> None:
    """Spend the same time as a real check, so an unknown e-mail is not distinguishable by timing."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password(secrets.token_urlsafe(12))
    verify_password(password, _dummy_hash)


# ------------------------------------------------------------ public view
def public_user(row: dict) -> dict:
    """The few fields the UI keeps in session state (never the password hash)."""
    return {k: row[k] for k in ("user_id", "full_name", "email", "role")}


# ----------------------------------------------------------- registration
@dataclass
class RegistrationResult:
    ok: bool
    errors: dict[str, str] = field(default_factory=dict)  # field name -> message
    user_id: int | None = None


def validate_registration(full_name: str, email: str, password: str, confirm: str) -> dict[str, str]:
    errors: dict[str, str] = {}
    name, mail = clean_name(full_name), normalize_email(email)
    if (e := validate_full_name(name)):
        errors["full_name"] = e
    if (e := validate_email(mail)):
        errors["email"] = e
    if (e := password_error(password, mail, name)):
        errors["password"] = e
    if "password" not in errors and password != confirm:
        errors["confirm"] = "Passwords do not match."
    elif not confirm:
        errors["confirm"] = "Confirm your password."
    return errors


def register_user(full_name: str, email: str, password: str, confirm: str) -> RegistrationResult:
    """Public sign-up. ALWAYS creates a normal user (role cannot be chosen by the caller)."""
    errors = validate_registration(full_name, email, password, confirm)
    if errors:
        return RegistrationResult(False, errors)
    uid = users.create_user(clean_name(full_name), normalize_email(email), hash_password(password), "user")
    if uid is None:
        return RegistrationResult(False, {"email": "An account with this email already exists. Please sign in."})
    log.info("Registered user %s", uid)
    return RegistrationResult(True, user_id=uid)


def create_admin(full_name: str, email: str, password: str) -> int:
    """Controlled admin creation (CLI). If the e-mail already exists the account is promoted
    to admin, re-activated and given the new password. Returns the user id."""
    name, mail = clean_name(full_name), normalize_email(email)
    for err in (validate_full_name(name), validate_email(mail), password_error(password, mail, name)):
        if err:
            raise ValueError(err)
    uid = users.create_user(name, mail, hash_password(password), "admin")
    if uid is not None:
        return uid
    row = users.get_by_email(mail)
    users.set_role(row["user_id"], "admin")
    users.set_active(row["user_id"], True)
    users.set_password_hash(row["user_id"], hash_password(password), revoke_sessions=True)
    users.clear_lock(row["user_id"])
    return row["user_id"]


# ------------------------------------------------------------------ login
@dataclass
class AuthResult:
    status: str  # ok | invalid | locked | inactive | error
    user: dict | None = None
    message: str = ""
    retry_minutes: int | None = None


def _minutes_left(until: datetime) -> int:
    secs = (until - datetime.now(timezone.utc)).total_seconds()
    return max(1, int(secs // 60) + (1 if secs % 60 else 0))


def authenticate(email: str, password: str) -> AuthResult:
    """Check credentials against PostgreSQL. Never raises for bad credentials."""
    cfg = auth_settings()
    mail = normalize_email(email)
    generic = AuthResult("invalid", message="Incorrect email or password.")
    if validate_email(mail) or not password or len(password) > PASSWORD_MAX * 4:
        _burn_time(password or "x")
        return generic
    try:
        row = users.get_by_email(mail)
        if row is None:
            _burn_time(password)
            return generic
        now = datetime.now(timezone.utc)
        if row["locked_until"] is not None:
            if row["locked_until"] > now:
                return AuthResult("locked", message="Too many failed attempts. Try again in "
                                  f"{_minutes_left(row['locked_until'])} minute(s).",
                                  retry_minutes=_minutes_left(row["locked_until"]))
            users.clear_lock(row["user_id"])  # lock expired: start counting from zero again
            row["failed_login_attempts"] = 0
        if not verify_password(password, row["password_hash"]):
            st = users.record_failed_login(row["user_id"], cfg.max_failed_attempts, cfg.lockout_minutes)
            if st["locked_until"] is not None and st["locked_until"] > now:
                log.warning("Account %s locked after repeated failed logins", row["user_id"])
                return AuthResult("locked", message=f"Too many failed attempts. Account locked for "
                                  f"{cfg.lockout_minutes} minutes.", retry_minutes=cfg.lockout_minutes)
            return generic
        if not row["is_active"]:  # only revealed to someone who knows the right password
            return AuthResult("inactive", message="This account has been deactivated. Contact an administrator.")
        users.record_successful_login(row["user_id"])
        if needs_rehash(row["password_hash"]):
            users.set_password_hash(row["user_id"], hash_password(password))
        return AuthResult("ok", user=public_user(row))
    except Exception as exc:  # noqa: BLE001 - database problems must not leak details to the login form
        log.error("Login check failed: %s", type(exc).__name__)
        return AuthResult("error", message="The sign-in service is unavailable right now. "
                                           "Check that PostgreSQL is running and try again.")


# --------------------------------------------------------- remember me
def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_remember_token(user_id: int) -> str:
    """Create a random 256-bit token. Only its SHA-256 is stored in the database."""
    token = secrets.token_urlsafe(32)
    users.create_session(user_id, _token_hash(token), auth_settings().remember_days)
    return token


def user_from_token(token: str | None) -> dict | None:
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", token):
        return None
    row = users.get_user_for_session(_token_hash(token))
    return public_user(row) if row else None


def revoke_token(token: str | None) -> None:
    if token:
        users.delete_session(_token_hash(token))


def refresh_user(user_id: int) -> dict | None:
    """Current public data of an ACTIVE user, or None (deleted/deactivated)."""
    row = users.get_by_id(user_id)
    return public_user(row) if row and row["is_active"] else None


# ----------------------------------------------------------------- admin
class AdminActionError(ValueError):
    """Raised with a message that is safe to show to the administrator."""


def _require_admin(actor_id: int) -> None:
    actor = users.get_by_id(actor_id)
    if not actor or not actor["is_active"] or actor["role"] != "admin":
        raise AdminActionError("Administrator access is required.")


def admin_set_active(actor_id: int, target_id: int, active: bool) -> None:
    _require_admin(actor_id)
    if actor_id == target_id and not active:
        raise AdminActionError("You cannot deactivate your own account.")
    res = users.set_active(target_id, active)
    if res == "not_found":
        raise AdminActionError("User not found.")
    if res == "last_admin":
        raise AdminActionError("At least one active administrator must remain.")


def admin_set_role(actor_id: int, target_id: int, role: str) -> None:
    _require_admin(actor_id)
    if role not in ROLES:
        raise AdminActionError("Unknown role.")
    if actor_id == target_id and role != "admin":
        raise AdminActionError("You cannot remove your own administrator role.")
    res = users.set_role(target_id, role)
    if res == "not_found":
        raise AdminActionError("User not found.")
    if res == "last_admin":
        raise AdminActionError("At least one active administrator must remain.")


def admin_unlock(actor_id: int, target_id: int) -> None:
    _require_admin(actor_id)
    users.clear_lock(target_id)


def admin_reset_password(actor_id: int, target_id: int, new_password: str) -> None:
    _require_admin(actor_id)
    target = users.get_by_id(target_id)
    if not target:
        raise AdminActionError("User not found.")
    err = password_error(new_password, target["email"], target["full_name"])
    if err:
        raise AdminActionError(err)
    users.set_password_hash(target_id, hash_password(new_password), revoke_sessions=True)
    users.clear_lock(target_id)

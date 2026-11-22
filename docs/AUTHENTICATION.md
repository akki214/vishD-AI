# Login, Sign up and user roles

vishD-AI now requires an account. Accounts live in PostgreSQL (`users` table) and every analysis is owned
by the account that created it.

## What changed
| Area | Change |
|---|---|
| `database/migrations/001_auth_users.sql` | New `users` + `auth_sessions` tables; `user_id` column on `analysis_results` and `prediction_history`. Idempotent, never drops or deletes. |
| `database/init_db.py` | Applies `schema.sql`, then every `database/migrations/*.sql` (one transaction). |
| `database/user_repository.py` | All SQL for accounts (parameterised). |
| `backend/auth_service.py` | Validation, scrypt hashing, registration, login + lock-out, remember-me tokens, admin actions. |
| `frontend/auth.py` | Login / Sign up pages, session handling, `scoped()` / `scope_user_id()` helpers (replaces the old shared-password gate). |
| `frontend/pages/user_management.py` | Admin-only page. |
| `database/create_admin.py` | Controlled creation of the first administrator. |
| `database/repository.py`, `analytics_repository.py`, `backend/history_service.py`, `pipeline.py`, `batch.py`, `analytics_service.py` | Optional `user_id` argument: saves record the owner, reads/deletes can be limited to one owner. |
| `app.py`, `frontend/state.py` and the History / Dashboard / Insights / Analytics / Analyze / Batch pages | Sidebar user card + Sign out, route guard for admin pages, every query scoped to the signed-in user. |

## Roles
* **User** (the only role sign-up can create): Dashboard, Combined / Voice / Phishing analysis, Batch, Results,
  History, Analytics Dashboard and Threat Insights - all showing **only their own** records. Cannot open
  Settings, System Status or User Management.
* **Administrator**: everything above across **all** users (system-wide analytics, records without an owner),
  plus Settings, System Status and User Management (activate/deactivate, change role, clear lock, reset password).
  The last active administrator can never be deactivated or demoted.

Records saved before accounts existed (or through the FastAPI key) have no owner: only administrators see them.
`python -m database.create_admin --claim-legacy` assigns them to one administrator.

## First administrator
```powershell
python -m database.init_db            # once (also runs automatically on the first login page)
python -m database.create_admin       # asks for name, email and a hidden password (typed twice)
```
Run it again with an existing email to promote that account, re-activate it and set a new password.
Nothing else can create an administrator: the Sign up form has no role field and the server ignores any role.

## Security design
* Passwords: scrypt (N=2^15, r=8, p=1), random 16-byte salt per password, parameters stored with the hash.
  Plain-text passwords are never stored or logged.
* Strong-password rules: >= 10 characters (`AUTH_MIN_PASSWORD_LENGTH`), upper, lower, digit, special character,
  no spaces, not a common password, must not contain the email name or the user's name.
* Wrong password and unknown email give the same message and similar timing.
* Lock-out: 5 wrong passwords (`AUTH_MAX_FAILED_ATTEMPTS`) lock the account for 15 minutes (`AUTH_LOCKOUT_MINUTES`);
  an administrator can clear the lock. Each browser session is also slowed down after repeated failures.
* Deactivated users cannot log in; a signed-in user is re-checked against the database every 30 seconds, so
  deactivation or a role change takes effect quickly.
* SQL: every value is a bound parameter. Per-user isolation is enforced in SQL (`WHERE user_id = ...`), and a
  record that belongs to someone else behaves exactly like a record that does not exist.
* Admin pages are blocked on the server side (`app.py`), not just hidden from the sidebar.
* Sign out clears the whole Streamlit session (including any cached result of that user) and revokes the
  remember-me token.
* **Remember me** (optional, off by default): a random 256-bit token is stored hashed in PostgreSQL and in a browser
  cookie for 30 days (`AUTH_REMEMBER_DAYS`). Streamlit cannot set `HttpOnly` cookies, so the cookie is readable by
  scripts on the page. Use it only on your own device; set `AUTH_COOKIE_SECURE=true` when serving over HTTPS.
* Email-based password reset is not included (no mail server). An administrator resets passwords.

## Notes
* `DASHBOARD_PASSWORD` / `DASHBOARD_ADMIN_PASSWORD` in `.env` are no longer used (accounts replace them).
* The optional FastAPI service keeps its own `API_KEY` / `ADMIN_API_KEY` and is not tied to user accounts: analyses
  made through it have no owner and are visible to administrators only.
* The system-wide retention clean-up still runs once per browser session; it is a global policy, not per user.

## Manual test checklist
1. Open the app: the Login page appears (no sidebar, no dashboard).
2. Create Account with mismatching passwords / invalid email / weak password: the matching error shows.
3. Create Account with valid data: "Account created" and you are on the Login page; the email is pre-filled.
4. Create Account again with the same email (any letter case): "already exists".
5. Login with a wrong password: "Incorrect email or password."; five times in a row locks the account.
6. Login correctly: dashboard opens; your name, email and role badge show in the sidebar.
7. Click Sign out: back to Login. Press Back / reload: still Login.
8. As a normal user: no Settings / System Status / User Management in the sidebar.
9. Run an analysis, restart the app (`Ctrl+C`, `streamlit run app.py`), sign in again: the account and history persist.
10. Create a second user: History / Dashboard / Analytics show none of the first user's analyses.
11. Sign in as the administrator: you see all analyses and the User Management page.
12. Deactivate a user in User Management: that user cannot sign in (a signed-in session ends within ~30 s).

Automated: `python -m pytest tests/test_auth.py` (database tests need `TEST_DATABASE_URL`, see README).

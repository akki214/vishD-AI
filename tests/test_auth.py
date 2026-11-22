"""Accounts, login, roles and per-user data. Pure-logic tests always run; database tests need
TEST_DATABASE_URL (a THROWAWAY PostgreSQL database, see conftest.py)."""
from datetime import datetime, timezone

import pytest

pytest.importorskip("sqlalchemy")
from sqlalchemy import text  # noqa: E402

from backend import auth_service as svc  # noqa: E402

GOOD = "Str0ng!Passw0rd"


# ------------------------------------------------------------ pure logic
def test_hash_is_salted_and_verifies():
    a, b = svc.hash_password(GOOD), svc.hash_password(GOOD)
    assert a != b                                   # random salt per password
    assert a.startswith("scrypt$") and GOOD not in a
    assert svc.verify_password(GOOD, a) and not svc.verify_password("wrong", a)
    assert not svc.verify_password(GOOD, "garbage") and not svc.needs_rehash(a)


@pytest.mark.parametrize("pw", ["short1!A", "alllowercase1!", "ALLUPPERCASE1!", "NoNumbers!!Here", "NoSpecial1234Ab",
                                "Has Space1!aaaa", "Password123!", "x" * 129 + "A1!"])
def test_weak_passwords_rejected(pw):
    assert svc.password_problems(pw)


def test_password_cannot_contain_email_name_or_name():
    assert svc.password_problems("Jonathan#2024xx", "jonathan@x.com", "")
    assert svc.password_problems("Sharma#2024xx", "a@b.com", "Priya Sharma")
    assert not svc.password_problems(GOOD, "a@b.com", "Priya Sharma")


@pytest.mark.parametrize("mail,ok", [("a@b.co", True), ("first.last+tag@sub.example.com", True), ("no-at.com", False),
                                     ("a@b", False), ("a b@c.com", False), ("", False), ("a@@b.com", False),
                                     ("a@b.c", False), ("x" * 250 + "@b.com", False)])
def test_email_validation(mail, ok):
    assert (svc.validate_email(svc.normalize_email(mail)) is None) is ok


def test_name_validation_allows_indian_scripts():
    assert svc.validate_full_name("Priya Sharma") is None
    assert svc.validate_full_name("प्रिया शर्मा") is None          # Hindi vowel signs are combining marks
    assert svc.validate_full_name("D'Souza-Rao Jr.") is None
    assert svc.validate_full_name("<script>alert(1)</script>")
    assert svc.validate_full_name("A") and svc.validate_full_name("")
    assert svc.clean_name("  Priya \u0000  \n Sharma ") == "Priya Sharma"


def test_registration_validation_messages():
    e = svc.validate_registration("Priya Sharma", "bad-email", GOOD, "other")
    assert "email" in e and "confirm" in e
    assert "password" in svc.validate_registration("Priya Sharma", "p@x.com", "weak", "weak")
    assert svc.validate_registration("Priya Sharma", "p@x.com", GOOD, GOOD) == {}


# -------------------------------------------------------- database-backed
def _register(name="Priya Sharma", email="priya@example.com", pw=GOOD):
    r = svc.register_user(name, email, pw, pw)
    assert r.ok, r.errors
    return r.user_id


def test_migration_is_idempotent_and_non_destructive(pg):
    from database import repository
    from database.init_db import init_schema
    from tests.test_database import audio, result

    repository.save_analysis(audio(), result("VG-OLD"))
    _register()
    init_schema()
    init_schema()
    counts = repository.table_counts()
    assert counts["analysis_results"] == 1 and counts["users"] == 1
    assert repository.get_analysis("VG-OLD")["user_id"] is None  # old rows stay, with no owner


def test_register_stores_hash_and_lowercase_email(pg):
    uid = _register(email="  Priya@Example.COM ")
    with pg.get_engine().connect() as c:
        row = c.execute(text("SELECT email, password_hash, role, is_active FROM users WHERE user_id=:i"),
                        {"i": uid}).one()
    assert row[0] == "priya@example.com" and row[2] == "user" and row[3] is True
    assert GOOD not in row[1] and row[1].startswith("scrypt$")


def test_duplicate_email_rejected_case_insensitively(pg):
    _register()
    r = svc.register_user("Other Person", "PRIYA@example.com", GOOD, GOOD)
    assert not r.ok and "already exists" in r.errors["email"]


def test_signup_cannot_create_admin(pg):
    uid = _register()
    with pg.get_engine().connect() as c:
        assert c.execute(text("SELECT role FROM users WHERE user_id=:i"), {"i": uid}).scalar_one() == "user"
    with pytest.raises(TypeError):
        svc.register_user("A B", "a@b.com", GOOD, GOOD, "admin")  # no role parameter exists


def test_login_success_and_generic_failures(pg):
    _register()
    ok = svc.authenticate(" Priya@Example.com", GOOD)
    assert ok.status == "ok" and ok.user["role"] == "user" and "password_hash" not in ok.user
    bad = svc.authenticate("priya@example.com", "Wrong-Pass1!")
    unknown = svc.authenticate("nobody@example.com", "Wrong-Pass1!")
    assert bad.status == unknown.status == "invalid" and bad.message == unknown.message
    assert svc.authenticate("not-an-email", GOOD).status == "invalid"


def test_lockout_after_repeated_failures_and_recovery(pg, monkeypatch):
    monkeypatch.setenv("AUTH_MAX_FAILED_ATTEMPTS", "3")
    uid = _register()
    for _ in range(2):
        assert svc.authenticate("priya@example.com", "Wrong-Pass1!").status == "invalid"
    assert svc.authenticate("priya@example.com", "Wrong-Pass1!").status == "locked"
    assert svc.authenticate("priya@example.com", GOOD).status == "locked"      # even the right password
    with pg.get_engine().begin() as c:                                           # lock expires
        c.execute(text("UPDATE users SET locked_until = now() - interval '1 minute' WHERE user_id=:i"), {"i": uid})
    assert svc.authenticate("priya@example.com", GOOD).status == "ok"


def test_inactive_user_cannot_log_in(pg):
    uid = _register()
    with pg.get_engine().begin() as c:
        c.execute(text("UPDATE users SET is_active = FALSE WHERE user_id=:i"), {"i": uid})
    assert svc.authenticate("priya@example.com", GOOD).status == "inactive"
    assert svc.authenticate("priya@example.com", "Wrong-Pass1!").status == "invalid"  # no info for wrong password


def test_remember_token_roundtrip_and_revocation(pg):
    uid = _register()
    token = svc.issue_remember_token(uid)
    with pg.get_engine().connect() as c:                                          # only the hash is stored
        assert token not in str(c.execute(text("SELECT * FROM auth_sessions")).all())
    assert svc.user_from_token(token)["user_id"] == uid
    assert svc.user_from_token("x" * 43) is None and svc.user_from_token(None) is None
    with pg.get_engine().begin() as c:                                            # deactivation kills the cookie
        c.execute(text("UPDATE users SET is_active = FALSE WHERE user_id=:i"), {"i": uid})
    assert svc.user_from_token(token) is None
    with pg.get_engine().begin() as c:
        c.execute(text("UPDATE users SET is_active = TRUE WHERE user_id=:i"), {"i": uid})
    assert svc.user_from_token(token)["user_id"] == uid
    svc.revoke_token(token)
    assert svc.user_from_token(token) is None


def test_expired_remember_token_rejected(pg):
    uid = _register()
    token = svc.issue_remember_token(uid)
    with pg.get_engine().begin() as c:
        c.execute(text("UPDATE auth_sessions SET expires_at = now() - interval '1 day'"))
    assert svc.user_from_token(token) is None


def test_create_admin_and_promote_existing(pg):
    aid = svc.create_admin("Ravi Admin", "admin@example.com", GOOD)
    assert svc.authenticate("admin@example.com", GOOD).user["role"] == "admin"
    uid = _register()
    assert svc.create_admin("Priya Sharma", "priya@example.com", "N3w!Passw0rd-xyz") == uid
    assert svc.authenticate("priya@example.com", "N3w!Passw0rd-xyz").user["role"] == "admin"
    assert aid != uid


def test_admin_actions_need_admin_and_keep_one_admin(pg):
    admin = svc.create_admin("Ravi Admin", "admin@example.com", GOOD)
    user = _register()
    with pytest.raises(svc.AdminActionError):
        svc.admin_set_role(user, user, "admin")                 # a normal user cannot promote anyone
    with pytest.raises(svc.AdminActionError):
        svc.admin_set_role(admin, admin, "user")                # cannot demote yourself
    with pytest.raises(svc.AdminActionError):
        svc.admin_set_active(admin, admin, False)               # cannot deactivate yourself
    svc.admin_set_role(admin, user, "admin")                    # promote, then the other admin may be demoted
    svc.admin_set_role(user, admin, "user")
    from database import user_repository as ur
    assert ur.set_role(user, "user") == "last_admin"            # repository-level guard on the last admin
    assert ur.set_active(user, False) == "last_admin"
    svc.admin_reset_password(user, admin, "R3set!Passw0rd-zz")
    assert svc.authenticate("admin@example.com", "R3set!Passw0rd-zz").status == "ok"
    with pytest.raises(svc.AdminActionError):
        svc.admin_reset_password(user, admin, "weak")


# ------------------------------------------------- per-user data isolation
def _save(uid, aid, **kw):
    from backend import history_service
    from database import repository
    from tests.test_database import audio, result

    a, r = audio(f"{aid}.wav"), result(aid, **kw)
    hist = history_service.build_history_row(aid, a, r, None, False, user_id=uid)
    repository.save_analysis(a, r, history=hist, user_id=uid)


def test_users_only_see_their_own_analyses(pg):
    from database import analytics_repository as ar
    from database import repository
    from backend import analytics_service as svc_a

    u1, u2 = _register(email="u1@example.com"), _register("Other Person", "u2@example.com")
    _save(u1, "VG-U1A")
    _save(u1, "VG-U1B")
    _save(u2, "VG-U2A")
    _save(None, "VG-LEGACY")                                    # no owner: admin-only
    ids = lambda rows: sorted(r["analysis_id"] for r in rows)   # noqa: E731
    assert ids(repository.list_analyses({"user_id": u1})) == ["VG-U1A", "VG-U1B"]
    assert ids(repository.list_analyses({"user_id": u2})) == ["VG-U2A"]
    assert len(repository.list_analyses({})) == 4               # admin / unscoped
    assert repository.count_analyses({"user_id": u2}) == 1
    assert repository.kpis(user_id=u1)["total"] == 2 and repository.kpis()["total"] == 4
    assert len(repository.insights_frame(user_id=u1)) == 2
    assert repository.distinct_languages(user_id=u2) == ["Hindi"]
    assert repository.get_analysis("VG-U1A", u2) is None and repository.get_analysis("VG-U1A", u1)
    assert repository.get_analysis("VG-LEGACY", u1) is None and repository.get_analysis("VG-LEGACY")
    assert ar.count_history({"user_id": u1}) == 2 and ar.count_history({}) == 4
    assert ar.overview({"user_id": u2})["total"] == 1
    assert ar.get_history("VG-U2A", u1) is None and ar.get_history("VG-U2A", u2)
    assert svc_a.overview({"user_id": u1})["total"] == 2
    assert svc_a.errors({"user_id": u1})["storage"]["orphan_files"] == 0


def test_user_cannot_delete_label_or_open_someone_elses_record(pg):
    from backend import history_service as hs
    from database import analytics_repository as ar
    from database import repository

    u1, u2 = _register(email="u1@example.com"), _register("Other Person", "u2@example.com")
    _save(u1, "VG-MINE")
    with pytest.raises(hs.HistoryNotFound):
        hs.delete_test("VG-MINE", u2)
    with pytest.raises(hs.HistoryNotFound):
        hs.load_audio("VG-MINE", u2)
    with pytest.raises(hs.HistoryNotFound):
        hs.set_ground_truth("VG-MINE", "human", None, None, u2)
    assert repository.delete_analysis("VG-MINE", u2) is None and repository.get_analysis("VG-MINE")
    assert ar.clear_audio("VG-MINE", u2) is False
    assert hs.delete_test("VG-MINE", u1)["record_deleted"] is True
    assert repository.get_analysis("VG-MINE") is None


def test_admin_can_claim_legacy_records(pg):
    from database import repository
    from database import user_repository as ur

    admin = svc.create_admin("Ravi Admin", "admin@example.com", GOOD)
    _save(None, "VG-OLD1")
    assert repository.count_analyses({"user_id": admin}) == 0
    assert ur.claim_legacy_records(admin) == {"analysis_results": 1, "prediction_history": 1}
    assert repository.count_analyses({"user_id": admin}) == 1


def test_deleting_a_user_keeps_their_analyses(pg):
    from database import repository

    uid = _register()
    _save(uid, "VG-KEEP")
    with pg.get_engine().begin() as c:
        c.execute(text("DELETE FROM users WHERE user_id=:i"), {"i": uid})
    assert repository.get_analysis("VG-KEEP")["user_id"] is None  # FK is ON DELETE SET NULL

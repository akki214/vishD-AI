"""Create (or promote) the first administrator from the command line.

Usage (PowerShell, from the project folder):
    python -m database.create_admin
    python -m database.create_admin --email you@example.com --name "Your Name"
    python -m database.create_admin --claim-legacy      # also take ownership of old, owner-less analyses

The password is asked for interactively (hidden, typed twice) and is never printed, logged or stored
in plain text. If the e-mail already has an account it is promoted to administrator, re-activated and
given the new password. Sign-up in the app can never create an administrator.
"""
from __future__ import annotations

import argparse
import getpass
import sys

from backend import auth_service
from database import user_repository as users
from database.connection import short_error
from database.init_db import init_schema


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Create or promote a vishD-AI administrator account.")
    ap.add_argument("--email", help="administrator e-mail (asked for if omitted)")
    ap.add_argument("--name", help="full name (asked for if omitted)")
    ap.add_argument("--claim-legacy", action="store_true",
                    help="assign all analyses recorded before accounts existed to this administrator")
    args = ap.parse_args(argv)

    try:
        init_schema()  # idempotent: makes sure the users table exists
        name = auth_service.clean_name(args.name or input("Full name: "))
        email = auth_service.normalize_email(args.email or input("Email: "))
        for err in (auth_service.validate_full_name(name), auth_service.validate_email(email)):
            if err:
                print(f"[ERROR] {err}", file=sys.stderr)
                return 2
        pw = getpass.getpass("Password (hidden): ")
        if pw != getpass.getpass("Repeat password: "):
            print("[ERROR] Passwords do not match.", file=sys.stderr)
            return 2
        err = auth_service.password_error(pw, email, name)
        if err:
            print(f"[ERROR] {err}", file=sys.stderr)
            return 2
        existing = users.get_by_email(email)
        uid = auth_service.create_admin(name, email, pw)
        print(f"[OK] Administrator {'promoted' if existing else 'created'}: {email} (user id {uid}).")
        if args.claim_legacy:
            moved = users.claim_legacy_records(uid)
            print(f"[OK] Legacy records assigned: {moved['analysis_results']} analyses, "
                  f"{moved['prediction_history']} history rows.")
        return 0
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] {type(exc).__name__}: {short_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

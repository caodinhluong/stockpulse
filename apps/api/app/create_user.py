"""Add an account: python -m app.create_user EMAIL ROLE "Full name" (the password is asked for, or read from stdin)."""
from __future__ import annotations

import argparse
import getpass
import sys

from app.db import DEMO_USERS, get_conn, init_db
from app.engine.auth import ROLE_RANK, hash_password

MIN_PASSWORD_LENGTH = 12


def create_user(email: str, role: str, full_name: str, password: str) -> None:
    email = email.strip().lower()
    if "@" not in email:
        raise ValueError(f"'{email}' is not an email address.")
    if email in DEMO_USERS:
        raise ValueError(f"{email} is reserved for demo data.")
    if role not in ROLE_RANK:
        raise ValueError(f"Role must be one of {', '.join(ROLE_RANK)}.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"The password needs at least {MIN_PASSWORD_LENGTH} characters.")
    init_db()
    with get_conn() as conn:
        added = conn.execute(
            """
            INSERT INTO users (email, full_name, role, password_hash)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (email) DO NOTHING
            RETURNING id
            """,
            (email, full_name.strip() or email, role, hash_password(password)),
        ).fetchone()
        if not added:
            raise ValueError(f"There is already an account for {email}.")
        conn.execute(
            """
            INSERT INTO audit_logs (actor_email, actor_role, action, entity_id, summary)
            VALUES ('system', 'SYSTEM', 'USER_CREATED', %s, %s)
            """,
            (email, f"Created {role} account {email} from the command line"),
        )


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.create_user", description="Add a StockPulse account.")
    parser.add_argument("email")
    parser.add_argument("role", choices=list(ROLE_RANK))
    parser.add_argument("full_name")
    args = parser.parse_args()
    password = getpass.getpass("Password: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
    try:
        create_user(args.email, args.role, args.full_name, password)
    except ValueError as err:
        print(err, file=sys.stderr)
        return 1
    print(f"Created {args.role} account {args.email.strip().lower()}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

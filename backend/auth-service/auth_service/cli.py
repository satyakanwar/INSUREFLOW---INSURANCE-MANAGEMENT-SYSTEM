"""Administrative CLI for Auth.

  python -m auth_service.cli create-superadmin --email admin@example.com --name "Asha Rao"
  python -m auth_service.cli seed-demo-users          # synthetic staff + customer, random passwords

Passwords are never accepted on the command line (they would end up in shell history).
"""

import argparse
import getpass
import secrets
import string
import sys
from pathlib import Path

from sqlalchemy import select

from insureflow_common.db import Database
from insureflow_common.security import CUSTOMER

from .config import REPO_ROOT, Settings
from .crypto import hash_password, validate_password_policy
from .models import User, UserRole

DEMO_USERS = [
    ("superadmin@insureflow.example", "Meera Iyer", "staff", ["SUPER_ADMIN"]),
    ("admin@insureflow.example", "Rahul Verma", "staff", ["ADMIN"]),
    ("underwriter@insureflow.example", "Kavya Nair", "staff", ["UNDERWRITER"]),
    ("claims@insureflow.example", "Arjun Mehta", "staff", ["CLAIMS_OFFICER"]),
    ("priya.sharma@example.com", "Priya Sharma", "customer", [CUSTOMER]),
]


def _random_password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(14))
        if any(c.isdigit() for c in pw) and any(c.isalpha() for c in pw):
            return pw


def _create(db: Database, email: str, name: str, user_type: str, roles: list[str], password: str) -> bool:
    with db.session() as s:
        if s.scalar(select(User).where(User.email == email)):
            return False
        user = User(email=email, full_name=name, user_type=user_type, password_hash=hash_password(password), email_verified=True)
        user.roles = [UserRole(role=r) for r in roles]
        s.add(user)
        if user_type == "customer":
            from insureflow_common.events import record_event

            from .db import OutboxEvent

            s.flush()
            record_event(
                s,
                OutboxEvent,
                producer="auth-service",
                event_type="CustomerRegistered",
                payload={"user_id": user.id, "email": email, "full_name": name, "phone": "+919800000001"},
            )
        elif user_type == "staff":
            from insureflow_common.events import record_event

            from .db import OutboxEvent

            s.flush()
            record_event(
                s,
                OutboxEvent,
                producer="auth-service",
                event_type="StaffUserCreated",
                payload={"user_id": user.id, "email": email, "full_name": name, "phone": None, "roles": roles},
            )
        s.commit()
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="auth_service.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("create-superadmin")
    p1.add_argument("--email", required=True)
    p1.add_argument("--name", required=True)
    sub.add_parser("seed-demo-users")
    args = parser.parse_args(argv)

    db = Database(Settings().database_url)
    if args.cmd == "create-superadmin":
        pw = getpass.getpass("Password: ")
        if pw != getpass.getpass("Repeat password: "):
            print("Passwords do not match", file=sys.stderr)
            return 1
        validate_password_policy(pw)
        created = _create(db, args.email.lower(), args.name, "staff", ["SUPER_ADMIN"], pw)
        print("Super admin created" if created else "A user with that email already exists")
        return 0

    out = REPO_ROOT / "var" / "demo-credentials.txt"
    lines = ["# Synthetic demo accounts for LOCAL development only. Delete this file when done.\n"]
    for email, name, user_type, roles in DEMO_USERS:
        pw = _random_password()
        if _create(db, email, name, user_type, roles, pw):
            lines.append(f"{','.join(roles):<15} {email:<32} {pw}\n")
            print(f"created {email} ({','.join(roles)})")
        else:
            print(f"exists  {email} (password unchanged)")
    if len(lines) > 1:
        out.parent.mkdir(parents=True, exist_ok=True)
        with Path(out).open("a", encoding="utf-8") as f:
            f.writelines(lines)
        print(f"Passwords written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

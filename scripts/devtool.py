#!/usr/bin/env python
"""InsureFlow developer tool (cross-platform; the PowerShell scripts call this).

python scripts/devtool.py init-env            # create .env files, JWT keys and local secrets (idempotent)
python scripts/devtool.py setup-db            # create per-service roles + databases (+ _test) - never drops
python scripts/devtool.py migrate             # alembic upgrade head for every service
python scripts/devtool.py seed                # synthetic plans + demo users
python scripts/devtool.py check               # verify databases, RabbitMQ, keys
python scripts/devtool.py services            # print service table
python scripts/devtool.py upgrade-docker-env  # add settings new services need to an existing Compose .env (keeps the rest)
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import secrets
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VAR = ROOT / "var"
SECRETS_FILE = VAR / "local-secrets.json"

# name, python package, port, database, db role
SERVICES: list[tuple[str, str, int, str, str]] = [
    ("auth-service", "auth_service", 8001, "auth_db", "auth_svc"),
    ("customer-service", "customer_service", 8002, "customer_db", "customer_svc"),
    ("product-service", "product_service", 8003, "product_db", "product_svc"),
    ("quotation-service", "quotation_service", 8004, "quotation_db", "quotation_svc"),
    ("policy-service", "policy_service", 8005, "policy_db", "policy_svc"),
    ("payment-service", "payment_service", 8006, "payment_db", "payment_svc"),
    ("claims-service", "claims_service", 8007, "claims_db", "claims_svc"),
    ("document-service", "document_service", 8008, "document_db", "document_svc"),
    ("notification-service", "notification_service", 8009, "notification_db", "notification_svc"),
    ("audit-service", "audit_service", 8010, "audit_db", "audit_svc"),
    # Knowledge-base documents, chunks and conversations (ADR-017; it was stateless before)
    ("assistant-service", "assistant_service", 8011, "assistant_db", "assistant_svc"),
    # Multi-agent AI: conversations and agent run log (ADR-021)
    ("agent-service", "agent_service", 8012, "agent_db", "agent_svc"),
]
GATEWAY = ("api-gateway", "api_gateway", 8000)
# Stateless services: no database, no service client. Still get a .env from .env.example.
STATELESS: list[tuple[str, str, int]] = []


def _secrets() -> dict[str, str]:
    VAR.mkdir(exist_ok=True)
    data: dict[str, str] = json.loads(SECRETS_FILE.read_text()) if SECRETS_FILE.exists() else {}
    changed = False

    def ensure(key: str, n: int = 24) -> None:
        nonlocal changed
        if key not in data:
            data[key] = secrets.token_urlsafe(n)
            changed = True

    for name, *_ in SERVICES:
        ensure(f"db:{name}")
        ensure(f"client:{name}", 32)
    ensure(f"client:{GATEWAY[0]}", 32)
    for key in ("rabbitmq", "download_signing_key", "mock_payment_secret"):
        ensure(key, 32)
    if changed:
        SECRETS_FILE.write_text(json.dumps(data, indent=2))
        with contextlib.suppress(OSError):  # Windows ignores POSIX modes
            os.chmod(SECRETS_FILE, 0o600)
    return data


def cmd_init_env(args: argparse.Namespace) -> int:
    sec = _secrets()
    key_path = VAR / "keys" / "jwt_private.pem"
    if not key_path.exists():
        sys.path.insert(0, str(ROOT / "backend" / "auth-service"))
        from auth_service.crypto import generate_rsa_keypair

        generate_rsa_keypair(key_path)
        print(f"generated RSA key pair in {key_path.parent}")
    clients = {name: sec[f"client:{name}"] for name, *_ in SERVICES}
    clients[GATEWAY[0]] = sec[f"client:{GATEWAY[0]}"]
    for name, *_ in [*SERVICES, GATEWAY, *STATELESS]:
        if args.service and name != args.service:
            continue
        sdir = ROOT / "backend" / name
        example, env = sdir / ".env.example", sdir / ".env"
        if not example.exists():
            print(f"skip {name}: no .env.example")
            continue
        if env.exists() and not args.force:
            print(f"keep {env.relative_to(ROOT)} (use --force to regenerate)")
            continue
        text = example.read_text(encoding="utf-8")
        text = (
            text.replace("__DB_PASSWORD__", sec.get(f"db:{name}", ""))
            .replace("__SERVICE_CLIENT_SECRET__", sec.get(f"client:{name}", ""))
            .replace("__RABBITMQ_PASSWORD__", sec["rabbitmq"])
            .replace("__DOWNLOAD_SIGNING_KEY__", sec["download_signing_key"])
            .replace("__MOCK_PAYMENT_SECRET__", sec["mock_payment_secret"])
            .replace("__SERVICE_CLIENTS_JSON__", json.dumps(clients, separators=(",", ":")))
            .replace("__JWT_PRIVATE_KEY_PATH__", str(key_path).replace("\\", "/"))
            .replace("__JWT_PUBLIC_KEY_PATH__", str(key_path.with_name("jwt_public.pem")).replace("\\", "/"))
            .replace("__STORAGE_DIR__", str(VAR / "storage").replace("\\", "/"))
            .replace("__MAIL_DIR__", str(VAR / "mail").replace("\\", "/"))
        )
        env.write_text(text, encoding="utf-8")
        print(f"wrote {env.relative_to(ROOT)}")
    print("\nRabbitMQ user to create (see DEVELOPMENT_GUIDE.md section 6):")
    print(f"  rabbitmqctl add_user insureflow_app {sec['rabbitmq']}")
    return 0


def _admin_conn(url: str | None):  # type: ignore[no-untyped-def]
    import psycopg

    url = url or os.environ.get("PG_ADMIN_URL") or "postgresql://postgres@localhost:5432/postgres"
    password = os.environ.get("PGPASSWORD")
    if "@" in url and ":" not in url.split("//", 1)[1].split("@", 1)[0] and not password:
        password = getpass.getpass("PostgreSQL superuser (postgres) password: ")
    return psycopg.connect(url, password=password, autocommit=True)


def cmd_setup_db(args: argparse.Namespace) -> int:
    from psycopg import sql

    sec = _secrets()
    with _admin_conn(args.admin_url) as conn:
        for name, _pkg, _port, db, role in SERVICES:
            pw = sec[f"db:{name}"]
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
            if exists:
                conn.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw)))
            else:
                conn.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw)))
                print(f"created role {role}")
            for dbname in (db, f"{db}_test"):
                if not conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (dbname,)).fetchone():
                    conn.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(dbname), sql.Identifier(role)))
                    print(f"created database {dbname}")
                conn.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(dbname)))
                conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(dbname), sql.Identifier(role)))
    print("Databases ready. Each role can connect only to its own databases.")
    return 0


def _python() -> str:
    return sys.executable


def cmd_migrate(args: argparse.Namespace) -> int:
    rc = 0
    for name, *_ in SERVICES:
        if args.service and args.service != name:
            continue
        sdir = ROOT / "backend" / name
        print(f"== {name}")
        r = subprocess.run([_python(), "-m", "alembic", "upgrade", "head"], cwd=sdir)
        rc = rc or r.returncode
    return rc


def cmd_seed(args: argparse.Namespace) -> int:
    rc = 0
    for name, module in (("product-service", "product_service.seed"), ("auth-service", "auth_service.cli")):
        extra = ["seed-demo-users"] if name == "auth-service" else []
        print(f"== seeding {name}")
        r = subprocess.run([_python(), "-m", module, *extra], cwd=ROOT / "backend" / name)
        rc = rc or r.returncode
    return rc


def cmd_check(args: argparse.Namespace) -> int:
    ok = True
    key = VAR / "keys" / "jwt_private.pem"
    print(f"[{'OK' if key.exists() else 'FAIL'}] JWT key {key}")
    ok &= key.exists()
    try:
        from dotenv import dotenv_values  # type: ignore[import-not-found]
    except ImportError:
        dotenv_values = None
    for name, *_ in SERVICES:
        env = ROOT / "backend" / name / ".env"
        if not env.exists():
            print(f"[FAIL] {name}: .env missing (run init-env)")
            ok = False
            continue
        values = (
            dotenv_values(env)
            if dotenv_values
            else dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line and not line.startswith("#"))
        )
        url = (values.get("DATABASE_URL") or "").replace("+psycopg", "")
        try:
            import psycopg

            with psycopg.connect(url, connect_timeout=3) as c:
                c.execute("SELECT 1")
            print(f"[OK]   {name}: database reachable")
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] {name}: {str(exc).splitlines()[0]}")
            ok = False
    try:
        import pika

        values = dict(
            l.split("=", 1) for l in (ROOT / "backend/auth-service/.env").read_text().splitlines() if "=" in l and not l.startswith("#")
        )
        conn = pika.BlockingConnection(pika.URLParameters(values["RABBITMQ_URL"]))
        conn.close()
        print("[OK]   RabbitMQ reachable with insureflow_app on vhost insureflow")
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] RabbitMQ: {exc!r}")
        ok = False
    return 0 if ok else 1


def cmd_init_docker_env(args: argparse.Namespace) -> int:
    """Write the root .env used by docker compose (secrets generated once, kept in var/local-secrets.json).

    Section A (passwords, service secrets) is generated. Sections B-F (hosts, registry, Foundry, Search, OCR, Blob)
    are copied from .env.example with empty values for you to fill in. Nothing here is ever baked into an image.
    """
    sec = _secrets()
    target = ROOT / ".env"
    if target.exists() and not args.force:
        print(".env exists (use --force to regenerate)")
        return 0
    changed = False
    for key in ("postgres", "kyc_fingerprint"):
        if key not in sec:
            sec[key] = secrets.token_urlsafe(32)
            changed = True
    if changed:
        SECRETS_FILE.write_text(json.dumps(sec, indent=2))
    clients = {name: sec[f"client:{name}"] for name, *_ in SERVICES}
    clients[GATEWAY[0]] = sec[f"client:{GATEWAY[0]}"]
    prod = bool(args.client_host)
    client_host = args.client_host or "localhost"
    admin_host = args.admin_host or ("admin.localhost" if not prod else f"admin.{client_host.split('.', 1)[-1]}")
    scheme = "https" if prod else "http"
    lines = [
        "# Generated by scripts/devtool.py init-docker-env - DO NOT COMMIT, never copy into an image",
        "# ======================= A. Generated secrets =======================",
        f"APP_ENV={'prod' if prod else 'docker'}",
        f"POSTGRES_PASSWORD={sec['postgres']}",
        f"RABBITMQ_PASSWORD={sec['rabbitmq']}",
        f"MOCK_PAYMENT_SECRET={sec['mock_payment_secret']}",
        f"DOWNLOAD_SIGNING_KEY={sec['download_signing_key']}",
        f"SERVICE_CLIENTS_JSON={json.dumps(clients, separators=(',', ':'))}",
        f"GATEWAY_CLIENT_SECRET={sec['client:api-gateway']}",
        f"KYC_AI_FINGERPRINT_KEY={sec['kyc_fingerprint']}",
    ]
    for name, *_ in SERVICES:
        short = name.replace("-service", "").upper()
        lines += [f"{short}_DB_PASSWORD={sec[f'db:{name}']}", f"{short}_CLIENT_SECRET={sec[f'client:{name}']}"]
    # Sections B-F: the fill-in part of .env.example, with the host values set from the arguments.
    example = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    marker = next((i for i, line in enumerate(example) if "B. YOU FILL IN" in line), len(example))
    hosts = {
        "CLIENT_HOST": client_host,
        "ADMIN_HOST": admin_host,
        "PUBLIC_BASE_URL": f"{scheme}://{client_host}",
        "ADMIN_BASE_URL": f"{scheme}://{admin_host}",
    }
    lines.append("")
    for line in example[marker:]:
        key = line.split("=", 1)[0]
        lines.append(f"{key}={hosts[key]}" if key in hosts and "=" in line else line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    with contextlib.suppress(OSError):  # Windows ignores POSIX modes
        os.chmod(target, 0o600)
    print(f"wrote {target} - keep it out of Git. Now fill in sections B-F (Foundry, Search, Blob, registry).")
    return 0


def cmd_upgrade_docker_env(args: argparse.Namespace) -> int:
    """Add what newer services need to an EXISTING Compose .env (e.g. agent-service, ADR-021).

    Never changes or removes an existing line: it only appends missing <SERVICE>_DB_PASSWORD / _CLIENT_SECRET values
    and adds missing clients to SERVICE_CLIENTS_JSON (existing clients and secrets are kept). A backup is written first.
    Prints only the names of what it adds, never the values.
    """
    target = ROOT / ".env"
    if not target.exists():
        print(".env not found. For a new installation run: python scripts/devtool.py init-docker-env")
        return 1
    sec = _secrets()
    lines = target.read_text(encoding="utf-8").splitlines()
    values: dict[str, str] = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v
    appended: list[str] = []
    for name, *_ in SERVICES:
        short = name.replace("-service", "").upper()
        for key, value in ((f"{short}_DB_PASSWORD", sec[f"db:{name}"]), (f"{short}_CLIENT_SECRET", sec[f"client:{name}"])):
            if key not in values:
                appended.append(f"{key}={value}")
                values[key] = value
    added_clients: list[str] = []
    for i in range(len(lines) - 1, -1, -1):  # the last SERVICE_CLIENTS_JSON line is the one Compose uses
        if lines[i].startswith("SERVICE_CLIENTS_JSON="):
            try:
                clients = json.loads(lines[i].split("=", 1)[1])
            except json.JSONDecodeError:
                print("SERVICE_CLIENTS_JSON in .env is not valid JSON; fix it by hand. Nothing was changed.")
                return 1
            for name, *_ in SERVICES:
                if name not in clients:
                    clients[name] = values[f"{name.replace('-service', '').upper()}_CLIENT_SECRET"]
                    added_clients.append(name)
            lines[i] = f"SERVICE_CLIENTS_JSON={json.dumps(clients, separators=(',', ':'))}"
            break
    if not appended and not added_clients:
        print(".env is up to date; nothing to add.")
        return 0
    if args.dry_run:
        print("Would add:", ", ".join([a.split("=", 1)[0] for a in appended] + [f"SERVICE_CLIENTS_JSON[{c}]" for c in added_clients]))
        return 0
    backup = target.with_name(f".env.bak-{datetime.now():%Y%m%d%H%M%S}")
    shutil.copy2(target, backup)
    if appended:
        lines += ["", f"# Added by devtool upgrade-docker-env on {datetime.now():%Y-%m-%d}", *appended]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    with contextlib.suppress(OSError):
        os.chmod(target, 0o600)
        os.chmod(backup, 0o600)
    for a in appended:
        print(f"added {a.split('=', 1)[0]}")
    for c in added_clients:
        print(f"added service client {c} to SERVICE_CLIENTS_JSON")
    print(f"backup: {backup.name}. Now run: docker compose up -d   (auth-service restarts with the new client list)")
    return 0


def cmd_services(args: argparse.Namespace) -> int:
    print(f"{GATEWAY[0]:<22} {GATEWAY[1]:<22} {GATEWAY[2]}")
    for name, pkg, port, db, _ in SERVICES:
        print(f"{name:<22} {pkg:<22} {port}  {db}")
    for name, pkg, port in STATELESS:
        print(f"{name:<22} {pkg:<22} {port}  (no database)")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("init-env")
    a.add_argument("--force", action="store_true", help="overwrite existing .env files")
    a.add_argument("--service", help="only this service, e.g. --service assistant-service --force")
    b = sub.add_parser("setup-db")
    b.add_argument("--admin-url", help="superuser URL, default postgresql://postgres@localhost:5432/postgres")
    c = sub.add_parser("migrate")
    c.add_argument("--service")
    sub.add_parser("seed")
    sub.add_parser("check")
    sub.add_parser("services")
    d = sub.add_parser("init-docker-env")
    d.add_argument("--force", action="store_true")
    d.add_argument("--client-host", help="production client portal host, e.g. app.example.com (sets APP_ENV=prod, https)")
    d.add_argument("--admin-host", help="production admin portal host (default admin.<domain of --client-host>)")
    u = sub.add_parser("upgrade-docker-env")
    u.add_argument("--dry-run", action="store_true", help="only list what would be added")
    args = p.parse_args()
    return {
        "init-env": cmd_init_env,
        "setup-db": cmd_setup_db,
        "migrate": cmd_migrate,
        "seed": cmd_seed,
        "check": cmd_check,
        "services": cmd_services,
        "init-docker-env": cmd_init_docker_env,
        "upgrade-docker-env": cmd_upgrade_docker_env,
    }[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())

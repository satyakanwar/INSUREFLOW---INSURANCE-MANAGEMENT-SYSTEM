"""Operator CLI: set-password resets an existing account like the emailed reset link does."""

import pytest
from fastapi.testclient import TestClient

from auth_service import cli
from auth_service.config import Settings
from insureflow_common.db import Database

from .conftest import make_staff, outbox_types

EMAIL = "underwriter@insureflow.example"


def staff_login(client: TestClient, password: str):  # type: ignore[no-untyped-def]
    return client.post("/api/v1/auth/staff/login", json={"email": EMAIL, "password": password})


def run_cli(monkeypatch: pytest.MonkeyPatch, settings: Settings, args: list[str], typed: list[str]) -> int:
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    answers = iter(typed)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    return cli.main(args)


def test_set_password_unlocks_signs_out_and_audits(
    client: TestClient, db: Database, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_staff(db, EMAIL, ["UNDERWRITER"], password="Oldpass12345")
    assert staff_login(client, "Oldpass12345").status_code == 200  # session cookie now held by the client
    for _ in range(3):  # max_failed_logins=3 in tests -> locked
        staff_login(client, "Wrongpass999")
    assert staff_login(client, "Oldpass12345").status_code == 423

    rc = run_cli(monkeypatch, settings, ["set-password", "--email", EMAIL.upper()], ["Newpass12345", "Newpass12345"])

    assert rc == 0
    assert client.post("/api/v1/auth/refresh?portal=admin").status_code == 401  # old session revoked
    assert staff_login(client, "Oldpass12345").status_code == 401
    assert staff_login(client, "Newpass12345").status_code == 200  # unlocked, new password works
    assert "PasswordChanged" in outbox_types(db)


def test_set_password_unknown_email(db: Database, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run_cli(monkeypatch, settings, ["set-password", "--email", "nobody@x.example"], ["Newpass12345", "Newpass12345"]) == 1


def test_set_password_rejects_weak_or_mismatched_without_traceback(
    client: TestClient, db: Database, settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_staff(db, EMAIL, ["UNDERWRITER"], password="Oldpass12345")
    assert run_cli(monkeypatch, settings, ["set-password", "--email", EMAIL], ["short1", "short1"]) == 1
    assert "at least 10 characters" in capsys.readouterr().err
    assert run_cli(monkeypatch, settings, ["set-password", "--email", EMAIL], ["Newpass12345", "Other12345xx"]) == 1
    assert staff_login(client, "Oldpass12345").status_code == 200  # unchanged

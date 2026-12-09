"""In-process end-to-end harness.

Every service runs as its real FastAPI app on its own *_test PostgreSQL database. Service-to-service HTTP goes through
TestClients, the gateway reaches services through an ASGI transport, and events flow through an in-memory broker that
behaves like the RabbitMQ topic exchange (outbox -> relay -> per-service queues -> idempotent consumers).
"""

import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ["auth", "customer", "product", "quotation", "policy", "payment", "claims", "document", "notification", "audit"]
PORTS = {name: 8001 + i for i, name in enumerate(SERVICES)}
for name in [*SERVICES, "api"]:
    sys.path.insert(0, str(ROOT / "backend" / (f"{name}-service" if name != "api" else "api-gateway")))

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from insureflow_common.bus import InMemoryBroker, publish_pending
from insureflow_common.db import Database
from insureflow_common.events import process_event
from insureflow_common.http import ServiceClient
from insureflow_common.pytest_support import test_settings
from insureflow_common.security import TokenVerifier
from insureflow_common.testing import reset_database


class Lazy:
    """Resolves the target TestClient at call time (services reference each other)."""

    def __init__(self, registry: dict[str, TestClient], name: str) -> None:
        self.registry, self.name = registry, name

    def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
        return self.registry[self.name].request(*args, **kwargs)

    def stream(self, *args: Any, **kwargs: Any) -> Any:  # ServiceClient.get_bytes streams file downloads
        return self.registry[self.name].stream(*args, **kwargs)


class PortTransport(httpx.AsyncBaseTransport):
    """Routes the gateway's upstream calls (http://localhost:80xx) to the in-process ASGI apps."""

    def __init__(self, apps: dict[int, Any]) -> None:
        self.transports = {port: httpx.ASGITransport(app=app) for port, app in apps.items()}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self.transports[request.url.port].handle_async_request(request)  # type: ignore[index]


class System:
    def __init__(self, tmp: Path) -> None:
        import importlib

        from auth_service.crypto import KeyManager

        pk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.keys = KeyManager(
            pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
            "insureflow-auth",
            "insureflow",
        )
        pub = self.keys.public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.verifier = TokenVerifier(issuer="insureflow-auth", audience="insureflow", public_key_pem=pub)
        self.broker = InMemoryBroker()
        self.clients: dict[str, TestClient] = {}
        self.dbs: dict[str, Database] = {}
        self.infra: dict[str, Any] = {}
        self.apps: dict[str, Any] = {}

        def svc_token() -> str:
            return self.keys.issue("e2e-service", ["SERVICE"], "service", 600)

        def sc(name: str) -> ServiceClient:
            return ServiceClient(f"{name}-service", "", svc_token, client=Lazy(self.clients, name))  # type: ignore[arg-type]

        for name in SERVICES:
            cfg = importlib.import_module(f"{name}_service.config")
            dbmod = importlib.import_module(f"{name}_service.db")
            main = importlib.import_module(f"{name}_service.main")
            extra: dict[str, Any] = {}
            if name == "payment":
                extra["mock_payment_secret"] = "e2e-mock-secret"
            if name == "document":
                extra.update(download_signing_key="e2e-signing", local_storage_dir=str(tmp / "storage"))
            if name == "notification":
                extra["mail_dir"] = str(tmp / "mail")
            if name == "claims":
                # AI claim assessment (ADR-019): no real model/OCR in tests; the test runs the worker itself.
                extra.update(claim_ai_worker_enabled=False, foundry_endpoint="", ocr_provider="none")
            if name == "customer":
                # AI KYC validation (ADR-020): same - no real model/OCR, worker driven by the test when needed.
                extra.update(kyc_ai_worker_enabled=False, foundry_endpoint="", ocr_provider="none")
            settings = test_settings(cfg.Settings, f"{name.upper()}_TEST_DATABASE_URL", **extra)
            db = Database(settings.database_url)
            reset_database(db.engine, dbmod.Base.metadata)
            self.dbs[name], self.infra[name] = db, dbmod.INFRA
            kwargs: dict[str, Any] = {"db": db, "bus": self.broker}
            if name == "auth":
                kwargs["keys"] = self.keys
            else:
                kwargs["verifier"] = self.verifier
            if name == "quotation":
                kwargs["clients"] = {"product": sc("product"), "policy": sc("policy")}
            if name == "policy":
                kwargs.update(clients={"quotation": sc("quotation"), "customer": sc("customer")}, run_scheduler=False)
            if name == "payment":
                kwargs["clients"] = {"policy": sc("policy")}
            if name == "claims":
                kwargs["clients"] = {"policy": sc("policy"), "document": sc("document"), "product": sc("product")}
            if name == "customer":
                kwargs["document_client"] = sc("document")
            if name == "document":
                kwargs["clients"] = {"policy": sc("policy"), "claims": sc("claims")}
            app = main.create_application(settings, **kwargs)
            self.apps[name] = app
            self.clients[name] = TestClient(app)
            handlers = app.state.handlers
            if handlers is not None:
                db_, processed = db, dbmod.INFRA[1]
                self.broker.subscribe(
                    f"{name}.events", handlers.binding_keys(), lambda msg, d=db_, p=processed, h=handlers: process_event(d, p, h, msg)
                )

        from api_gateway.config import Settings as GwSettings
        from api_gateway.main import create_application as gateway

        gw_settings = GwSettings(
            _env_file=None,
            cors_origins="",
            rate_limit_per_minute=10_000,
            auth_rate_limit_per_minute=1_000,  # type: ignore[call-arg]
            **{f"{n}_url": f"http://localhost:{p}" for n, p in PORTS.items()},
        )
        self.gateway_app = gateway(
            gw_settings,
            verifier=self.verifier,
            transport=PortTransport({PORTS[n]: self.apps[n] for n in SERVICES}),
            token_provider=svc_token,
        )

    def pump(self, rounds: int = 10) -> int:
        """Relay every outbox and deliver until the system is quiet. Returns messages delivered."""
        total = 0
        for _ in range(rounds):
            published = sum(publish_pending(self.dbs[n], self.infra[n][0], self.broker) for n in SERVICES)
            delivered = self.broker.deliver_all()
            total += delivered
            if not published and not delivered:
                break
        assert not self.broker.dead_letters, f"dead letters: {self.broker.dead_letters}"
        return total


@pytest.fixture(scope="session")
def system(tmp_path_factory: pytest.TempPathFactory) -> Iterator[System]:
    s = System(tmp_path_factory.mktemp("e2e"))
    yield s
    dump = os.environ.get("E2E_DUMP_EVENTS")
    if dump:  # used by scripts/gen_docs.py to publish real example payloads
        Path(dump).write_text(json.dumps(s.broker.published, indent=1, default=str))


@pytest.fixture(scope="session")
def gw(system: System) -> Iterator[TestClient]:
    with TestClient(system.gateway_app, base_url="http://localhost:8000") as c:
        yield c

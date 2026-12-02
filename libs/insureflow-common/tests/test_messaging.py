"""Messaging guarantees that do not need a live broker: topic matching, retry/DLQ routing, relay behaviour."""

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import DeclarativeBase

from insureflow_common.bus import InMemoryBroker, RabbitMQConsumer, publish_pending, topic_matches
from insureflow_common.db import Database, make_infra_tables
from insureflow_common.events import EventEnvelope, EventHandlers, process_event, record_event, routing_key_for


class Base(DeclarativeBase):
    pass


Outbox, Processed, Seq = make_infra_tables(Base)


@pytest.fixture
def db() -> Database:
    d = Database("sqlite:///:memory:")
    Base.metadata.create_all(d.engine)
    return d


def test_topic_matching() -> None:
    assert topic_matches("policy.policy.activated.*", "policy.policy.activated.v1")
    assert not topic_matches("policy.policy.activated.*", "policy.policy.activated.v1.extra")
    assert topic_matches("#", "anything.at.all.v2")
    assert routing_key_for("ClaimSettled", 2) == "claims.claim.settled.v2"
    with pytest.raises(KeyError):
        routing_key_for("NotAnEvent")


class FakeChannel:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []
        self.acked: list[int] = []

    def basic_publish(self, exchange: str, routing_key: str, body: bytes, properties: Any) -> None:
        self.published.append((routing_key, dict(properties.headers or {})))

    def basic_ack(self, tag: int) -> None:
        self.acked.append(tag)


def _consumer(handler: Any, max_retries: int = 3) -> RabbitMQConsumer:
    return RabbitMQConsumer("amqp://unused", "notification.events", ["#"], handler, max_retries=max_retries)


def test_failed_message_goes_to_retry_then_dlq() -> None:
    def boom(_: dict[str, Any]) -> None:
        raise RuntimeError("smtp down")

    c, ch = _consumer(boom), FakeChannel()
    body = json.dumps({"event_type": "X"}).encode()
    for retries in range(4):
        c._handle(ch, SimpleNamespace(delivery_tag=retries), SimpleNamespace(headers={"x-retry-count": retries}, message_id="m"), body)
    targets = [t for t, _ in ch.published]
    assert targets == [
        "notification.events.retry.0",
        "notification.events.retry.1",
        "notification.events.retry.2",
        "notification.events.dlq",
    ]
    assert ch.published[-1][1]["x-last-error"] == "smtp down"
    assert ch.acked == [0, 1, 2, 3]  # original is always acked; the copy carries the retry state


def test_poison_message_goes_straight_to_dlq() -> None:
    c, ch = _consumer(lambda m: None), FakeChannel()
    c._handle(ch, SimpleNamespace(delivery_tag=9), SimpleNamespace(headers=None, message_id="m"), b"{not json")
    assert ch.published[0][0] == "notification.events.dlq" and ch.acked == [9]


def test_successful_message_is_only_acked() -> None:
    seen: list[dict[str, Any]] = []
    c, ch = _consumer(seen.append), FakeChannel()
    c._handle(ch, SimpleNamespace(delivery_tag=1), SimpleNamespace(headers={}, message_id="m"), b'{"a": 1}')
    assert seen == [{"a": 1}] and ch.published == [] and ch.acked == [1]


def test_outbox_relay_keeps_events_when_broker_is_down(db: Database) -> None:
    with db.session() as s:
        record_event(s, Outbox, producer="t", event_type="KycVerified", payload={"customer_id": str(uuid.uuid4())})
        s.commit()

    class DownBus:
        def publish(self, *_: Any) -> None:
            raise ConnectionError("broker unreachable")

    assert publish_pending(db, Outbox, DownBus()) == 0
    with db.session() as s:
        row = s.query(Outbox).one()
        assert row.published_at is None and row.attempts == 1 and "unreachable" in row.last_error
    broker = InMemoryBroker()
    got: list[dict[str, Any]] = []
    broker.subscribe("q", ["customer.kyc.*.*"], got.append)
    assert publish_pending(db, Outbox, broker) == 1
    broker.deliver_all()
    assert got[0]["event_type"] == "KycVerified"
    assert publish_pending(db, Outbox, broker) == 0  # not published twice


def test_consumer_is_idempotent_and_rolls_back_on_error(db: Database) -> None:
    calls: list[str] = []
    handlers = EventHandlers()

    @handlers.on("ClaimApproved")
    def h(session: Any, env: EventEnvelope) -> None:
        calls.append(env.payload["n"])
        record_event(session, Outbox, producer="t", event_type="ClaimSettled", payload={"claim_id": "c"}, causation=env)
        if env.payload["n"] == "fail":
            raise ValueError("handler bug")

    msg = EventEnvelope(event_type="ClaimApproved", producer="t", payload={"n": "ok"}).model_dump(mode="json")
    assert process_event(db, Processed, handlers, msg) is True
    assert process_event(db, Processed, handlers, msg) is False
    bad = EventEnvelope(event_type="ClaimApproved", producer="t", payload={"n": "fail"}).model_dump(mode="json")
    with pytest.raises(ValueError):
        process_event(db, Processed, handlers, bad)
    with db.session() as s:
        assert s.query(Outbox).count() == 1  # the failed handler's outbox write was rolled back
        assert s.query(Processed).count() == 1
    unknown = EventEnvelope(event_type="KycVerified", producer="t", payload={}).model_dump(mode="json")
    assert process_event(db, Processed, handlers, unknown) is False

"""Event transport: RabbitMQ (production), in-memory (tests), null. Plus the outbox relay and consumer threads."""

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from sqlalchemy import select

from .db import Database, utcnow
from .events import EXCHANGE

log = logging.getLogger("insureflow.bus")

RETRY_DELAYS_MS = [10_000, 60_000, 300_000]


class EventBus(Protocol):
    def publish(self, envelope: dict[str, Any], routing_key: str) -> None: ...


class NullBus:
    def publish(self, envelope: dict[str, Any], routing_key: str) -> None:
        log.debug("NullBus dropped %s", routing_key)


def topic_matches(pattern: str, key: str) -> bool:
    regex = "^" + re.escape(pattern).replace(r"\#", ".*").replace(r"\*", "[^.]+") + "$"
    return re.match(regex, key) is not None


class InMemoryBroker:
    """Test double for RabbitMQ: queues per subscriber, topic matching, explicit delivery."""

    def __init__(self) -> None:
        self.queues: dict[str, list[dict[str, Any]]] = {}
        self.bindings: dict[str, list[str]] = {}
        self.consumers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self.published: list[dict[str, Any]] = []
        self.dead_letters: dict[str, list[dict[str, Any]]] = {}

    def subscribe(self, queue: str, patterns: list[str], callback: Callable[[dict[str, Any]], Any]) -> None:
        self.queues.setdefault(queue, [])
        self.bindings[queue] = patterns
        self.consumers[queue] = callback

    def publish(self, envelope: dict[str, Any], routing_key: str) -> None:
        self.published.append(envelope)
        for queue, patterns in self.bindings.items():
            if any(topic_matches(p, routing_key) for p in patterns):
                self.queues[queue].append(json.loads(json.dumps(envelope)))

    def deliver_all(self, max_retries: int = 3) -> int:
        delivered = 0
        for queue, messages in self.queues.items():
            while messages:
                msg = messages.pop(0)
                for attempt in range(max_retries + 1):
                    try:
                        self.consumers[queue](msg)
                        delivered += 1
                        break
                    except Exception:
                        log.exception("In-memory consumer %s failed (attempt %s)", queue, attempt + 1)
                        if attempt == max_retries:
                            self.dead_letters.setdefault(queue, []).append(msg)
        return delivered

    def pending(self) -> int:
        return sum(len(q) for q in self.queues.values())


class RabbitMQBus:
    """Publishes persistent messages with publisher confirms. One connection per thread."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._local = threading.local()

    def _channel(self) -> Any:
        import pika

        ch = getattr(self._local, "channel", None)
        if ch is not None and ch.is_open:
            return ch
        conn = pika.BlockingConnection(pika.URLParameters(self.url))
        ch = conn.channel()
        ch.exchange_declare(exchange=EXCHANGE, exchange_type="topic", durable=True)
        ch.confirm_delivery()
        self._local.connection = conn
        self._local.channel = ch
        return ch

    def publish(self, envelope: dict[str, Any], routing_key: str) -> None:
        import pika

        body = json.dumps(envelope).encode()
        props = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            message_id=str(envelope.get("event_id")),
            correlation_id=envelope.get("correlation_id"),
            type=envelope.get("event_type"),
            headers={"x-retry-count": 0},
        )
        try:
            self._channel().basic_publish(exchange=EXCHANGE, routing_key=routing_key, body=body, properties=props, mandatory=False)
        except Exception:
            self._local.channel = None
            raise

    def close(self) -> None:
        conn = getattr(self._local, "connection", None)
        if conn is not None and conn.is_open:
            conn.close()


def publish_pending(db: Database, outbox_model: Any, bus: EventBus, batch: int = 100) -> int:
    """Relay unpublished outbox rows to the bus. Safe with several relay instances (SKIP LOCKED)."""
    published = 0
    with db.session() as session:
        rows = session.scalars(
            select(outbox_model)
            .where(outbox_model.published_at.is_(None))
            .order_by(outbox_model.created_at)
            .limit(batch)
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            try:
                bus.publish(row.envelope, row.routing_key)
                row.published_at = utcnow()
                published += 1
            except Exception as exc:  # noqa: BLE001
                row.attempts += 1
                row.last_error = str(exc)[:500]
                log.warning("Outbox publish failed for %s: %s", row.id, exc)
                break
        session.commit()
    return published


class OutboxRelay(threading.Thread):
    def __init__(self, db: Database, outbox_model: Any, bus: EventBus, poll_seconds: float = 1.0) -> None:
        super().__init__(daemon=True, name="outbox-relay")
        self.db, self.outbox_model, self.bus, self.poll = db, outbox_model, bus, poll_seconds
        self._stop_event = threading.Event()

    def run(self) -> None:
        log.info("Outbox relay started")
        while not self._stop_event.is_set():
            try:
                n = publish_pending(self.db, self.outbox_model, self.bus)
                if n:
                    continue
            except Exception as exc:  # noqa: BLE001
                log.warning("Outbox relay error: %s", exc)
            self._stop_event.wait(self.poll)

    def stop(self) -> None:
        self._stop_event.set()


class RabbitMQConsumer(threading.Thread):
    """Consumes <service>.events with retry queues (TTL) and a dead-letter queue."""

    def __init__(
        self,
        url: str,
        queue: str,
        binding_keys: list[str],
        on_message: Callable[[dict[str, Any]], Any],
        max_retries: int = 3,
        prefetch: int = 10,
    ) -> None:
        super().__init__(daemon=True, name=f"consumer-{queue}")
        self.url, self.queue, self.binding_keys = url, queue, binding_keys
        self.on_message, self.max_retries, self.prefetch = on_message, max_retries, prefetch
        self._stopping = threading.Event()
        self._conn: Any = None

    def declare(self, ch: Any) -> None:
        ch.exchange_declare(exchange=EXCHANGE, exchange_type="topic", durable=True)
        ch.queue_declare(queue=self.queue, durable=True)
        ch.queue_declare(queue=f"{self.queue}.dlq", durable=True)
        for i, delay in enumerate(RETRY_DELAYS_MS):
            ch.queue_declare(
                queue=f"{self.queue}.retry.{i}",
                durable=True,
                arguments={"x-message-ttl": delay, "x-dead-letter-exchange": "", "x-dead-letter-routing-key": self.queue},
            )
        for key in self.binding_keys:
            ch.queue_bind(queue=self.queue, exchange=EXCHANGE, routing_key=key)

    def _handle(self, ch: Any, method: Any, props: Any, body: bytes) -> None:
        import pika

        headers = dict(props.headers or {})
        retries = int(headers.get("x-retry-count", 0))
        try:
            message = json.loads(body)
        except json.JSONDecodeError:
            log.error("Poison message on %s sent to DLQ", self.queue)
            ch.basic_publish(
                "", f"{self.queue}.dlq", body, pika.BasicProperties(delivery_mode=2, headers={**headers, "x-error": "invalid json"})
            )
            ch.basic_ack(method.delivery_tag)
            return
        try:
            self.on_message(message)
        except Exception as exc:  # noqa: BLE001
            new_headers = {**headers, "x-retry-count": retries + 1, "x-last-error": str(exc)[:300]}
            if retries < self.max_retries:
                target = f"{self.queue}.retry.{min(retries, len(RETRY_DELAYS_MS) - 1)}"
                log.warning("Handler failed for %s (retry %s): %s", message.get("event_type"), retries + 1, exc)
            else:
                target = f"{self.queue}.dlq"
                log.error("Handler failed for %s; moved to DLQ: %s", message.get("event_type"), exc)
            ch.basic_publish(
                "",
                target,
                body,
                pika.BasicProperties(delivery_mode=2, content_type="application/json", headers=new_headers, message_id=props.message_id),
            )
        ch.basic_ack(method.delivery_tag)

    def run(self) -> None:
        import pika

        backoff = 1.0
        while not self._stopping.is_set():
            try:
                self._conn = pika.BlockingConnection(pika.URLParameters(self.url))
                ch = self._conn.channel()
                self.declare(ch)
                ch.basic_qos(prefetch_count=self.prefetch)
                ch.basic_consume(queue=self.queue, on_message_callback=self._handle)
                log.info("Consuming %s (%s)", self.queue, ", ".join(self.binding_keys))
                backoff = 1.0
                ch.start_consuming()
            except Exception as exc:  # noqa: BLE001
                if self._stopping.is_set():
                    break
                log.warning("Consumer %s disconnected (%r); reconnecting in %.0fs", self.queue, exc, backoff)
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)

    def stop(self) -> None:
        self._stopping.set()
        conn = self._conn
        if conn is not None and conn.is_open:
            try:
                conn.add_callback_threadsafe(conn.close)
            except Exception as exc:  # noqa: BLE001 - connection already gone
                log.debug("Consumer close ignored: %s", exc)

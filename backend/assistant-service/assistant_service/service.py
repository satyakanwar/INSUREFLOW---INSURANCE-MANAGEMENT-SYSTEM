"""Knowledge base (help articles + live plan catalogue) and the ask() use case."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from .account import AccountFetcher, AccountSnapshot, is_account_question, topics_for
from .generator import AnswerGenerator, AskContext, Generated, Turn
from .knowledge_source import ArticleLoader, KnowledgeSourceError
from .retrieval import CUSTOMER, STAFF, Bm25Index, Chunk, Hit, plan_chunks

log = logging.getLogger("assistant.service")

PlanFetcher = Callable[[], list[dict[str, Any]]]


def http_plan_fetcher(product_url: str, timeout: float = 5.0) -> PlanFetcher:
    """Reads the public plan catalogue through product-service's API (never its database)."""

    def fetch() -> list[dict[str, Any]]:
        r = httpx.get(f"{product_url.rstrip('/')}/api/v1/plans", params={"pageSize": 100}, timeout=timeout)
        r.raise_for_status()
        items: list[dict[str, Any]] = r.json().get("items", [])
        return items

    return fetch


class KnowledgeBase:
    """Help articles (local folder or Azure Blob) + live plan catalogue, re-read every `refresh_seconds`.

    A failing source keeps its last good copy, so a Blob Storage or product-service outage never empties the index.
    """

    def __init__(self, load_articles: ArticleLoader, fetch_plans: PlanFetcher | None, refresh_seconds: float = 300.0) -> None:
        self.load_articles = load_articles
        self.fetch_plans = fetch_plans
        self.refresh_seconds = refresh_seconds
        self.articles: list[Chunk] = []
        self._plans: list[Chunk] = []
        # None = plans never loaded yet. (Not 0.0: time.monotonic() counts from boot, so on a machine up for less than
        # refresh_seconds - a fresh CI runner or a just-rebooted VM - "now - 0.0" looked fresh and plans never loaded.)
        self._loaded_at: float | None = None
        self._lock = threading.Lock()
        self.index = Bm25Index([])
        self._load_articles()
        self.index = Bm25Index(self.articles)

    @property
    def plan_count(self) -> int:
        return len(self._plans)

    def _load_articles(self) -> None:
        try:
            self.articles = self.load_articles() or self.articles
        except KnowledgeSourceError as exc:
            log.warning("Help articles unavailable (%s); keeping %d cached chunks", exc, len(self.articles))

    def _is_fresh(self) -> bool:
        return self._loaded_at is not None and time.monotonic() - self._loaded_at < self.refresh_seconds

    def _refresh_if_stale(self) -> None:
        if self._is_fresh():
            return
        with self._lock:
            if self._is_fresh():
                return
            if self._loaded_at is not None:  # articles were loaded in __init__; re-read them on later refreshes
                self._load_articles()
            self._loaded_at = time.monotonic()  # also throttles retries while a source is down
            if self.fetch_plans is not None:
                try:
                    self._plans = plan_chunks(self.fetch_plans())
                except (httpx.HTTPError, ValueError) as exc:
                    log.warning("Plan catalogue unavailable (%s); keeping %d cached plans", type(exc).__name__, len(self._plans))
            self.index = Bm25Index(self.articles + self._plans)
            log.info("Knowledge index rebuilt: %d article chunks, %d plans", len(self.articles), len(self._plans))

    def search(self, query: str, k: int, audiences: frozenset[str] = CUSTOMER) -> list[Hit]:
        self._refresh_if_stale()
        return self.index.search(query, k=k, audiences=audiences)


@dataclass(frozen=True)
class Asker:
    """Who is asking, from the verified token (never from the request body)."""

    audience: str = "customer"  # customer | staff
    customer_token: str | None = None  # set only for a verified customer token; used to read their own records


ANONYMOUS = Asker()


@dataclass
class Answer:
    result: Generated
    hits: list[Hit]
    account_pages: list[tuple[str, str]] = field(default_factory=list)  # (title, portal path) of records used


class Assistant:
    def __init__(
        self, knowledge: KnowledgeBase, generator: AnswerGenerator, top_k: int = 4, account_fetcher: AccountFetcher | None = None
    ) -> None:
        self.knowledge = knowledge
        self.generator = generator
        self.top_k = top_k
        self.account_fetcher = account_fetcher

    def ask(self, question: str, history: list[Turn], asker: Asker = ANONYMOUS) -> Answer:
        # Retrieve on the question plus the previous user turn, so follow-ups like "and for my parents?" keep their topic.
        prior = next((t.content for t in reversed(history) if t.role == "user"), "")
        query = f"{question} {prior}".strip()
        audiences = STAFF if asker.audience == "staff" else CUSTOMER
        hits = self.knowledge.search(query, self.top_k, audiences)

        account, pages = None, []
        if asker.customer_token and self.account_fetcher and is_account_question(question):
            topics = topics_for(query)
            account = self.account_fetcher(asker.customer_token).render(topics)
            pages = AccountSnapshot().pages(topics)

        result = self.generator.generate(question, hits, history, AskContext(asker.audience, account))
        # Question text and account records may contain personal details (non-negotiable 5): log sizes and provider only.
        log.info(
            "assistant answered: q_len=%d hits=%d audience=%s account=%s provider=%s",
            len(question),
            len(hits),
            asker.audience,
            account is not None,
            result.provider,
        )
        return Answer(result, hits, pages)

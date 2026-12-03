"""Signed-in customers' own records (BR-AS-06) and staff help (BR-AS-07)."""

import logging
import uuid
from typing import Any

import httpx
import pytest

from assistant_service.account import AccountSnapshot, http_account_fetcher, is_account_question, topics_for
from assistant_service.generator import STAFF_SYSTEM_PROMPT, SYSTEM_PROMPT, AskContext, AzureOpenAIGenerator, ExtractiveGenerator
from insureflow_common.testing import TokenFactory

# Never forwarded to the model: health flags, claim type, names, DOB, nominee.
FORBIDDEN = ("CRITICAL_ILLNESS", "Asha", "Ravi", "preExisting", "dateOfBirth", "smoker", "1985-01-01")


def h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def ask(client: Any, question: str, headers: dict[str, str] | None = None) -> Any:
    return client.post("/api/v1/assistant/ask", json={"question": question}, headers=headers or {})


# ---------- customer records ----------


def test_customer_gets_own_records_with_allow_listed_fields_only(client: Any, tokens: TokenFactory, generator: Any, account: Any) -> None:
    token = tokens.customer(uuid.uuid4())
    r = ask(client, "What is the status of my claim?", h(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["usedAccount"] is True
    assert body["sources"][0] == {"title": "Your claims", "url": "/claims"}
    assert account.tokens == [token]  # read with the customer's own token, so services enforce ownership (rule 4)
    ctx = generator.contexts[-1]
    assert ctx.audience == "customer"
    assert "CLM-2026-000045" in ctx.account and "UNDER_REVIEW" in ctx.account and "45000.00" in ctx.account
    assert "Your policies" not in ctx.account  # only the topic asked about
    for word in FORBIDDEN:
        assert word not in ctx.account, word


def test_general_question_does_not_read_records(client: Any, tokens: TokenFactory, generator: Any, account: Any) -> None:
    r = ask(client, "How long is a quote valid?", h(tokens.customer(uuid.uuid4())))
    assert r.status_code == 200 and r.json()["usedAccount"] is False
    assert account.tokens == [] and generator.contexts[-1].account is None


def test_anonymous_user_never_gets_records(client: Any, generator: Any, account: Any) -> None:
    r = ask(client, "What is the status of my claim?")
    assert r.status_code == 200 and r.json()["usedAccount"] is False
    assert account.tokens == [] and generator.contexts[-1].account is None


def test_invalid_token_is_rejected(client: Any) -> None:
    r = ask(client, "What is my policy status?", h("not.a.jwt"))
    assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_TOKEN"


def test_service_token_is_forbidden(client: Any, tokens: TokenFactory) -> None:
    assert ask(client, "my policy?", h(tokens.service())).status_code == 403


def test_records_are_not_logged(client: Any, tokens: TokenFactory, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        ask(client, "What is the status of my claim?", h(tokens.customer(uuid.uuid4())))
    messages = " ".join(rec.getMessage() for rec in caplog.records)
    assert "CLM-2026-000045" not in messages and "45000" not in messages  # non-negotiable 5
    assert "account=True" in messages


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What's the status of my claim?", True),
        ("Did I pay for POL-2026-000123?", True),
        ("Is CLM-2026-000045 approved", True),
        ("How long is a quote valid?", False),
        ("What does under review mean?", False),
    ],
)
def test_account_question_detection(question: str, expected: bool) -> None:
    assert is_account_question(question) is expected


def test_topics() -> None:
    assert topics_for("status of my claim") == {"claims"}
    assert topics_for("when does my policy expire and did my refund arrive") == {"policies", "payments"}
    assert topics_for("what's my status") == {"policies", "applications", "claims", "payments"}


def test_http_fetcher_forwards_token_applies_allow_list_and_survives_outage() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.port == 8006:
            return httpx.Response(503)
        if request.url.path == "/api/v1/claims":
            return httpx.Response(
                200, json={"items": [{"claimNo": "CLM-1", "status": "APPROVED", "memberName": "Asha", "claimType": "OTHER"}]}
            )
        return httpx.Response(200, json={"items": []})

    fetch = http_account_fetcher("http://policy:8005", "http://claims:8007", "http://payment:8006", transport=httpx.MockTransport(handler))
    snap = fetch("tok123")
    assert {r.headers["authorization"] for r in seen} == {"Bearer tok123"}
    assert all(r.url.params["pageSize"] == "10" for r in seen)
    assert snap.records["claims"] == [{"claimNo": "CLM-1", "status": "APPROVED"}]
    assert snap.unavailable == ["payments"]
    text = snap.render()
    assert "Your payments: not available right now." in text and "Your policies: none." in text


def test_extractive_mode_lists_records() -> None:
    snap = AccountSnapshot(records={"claims": [{"claimNo": "CLM-1", "status": "APPROVED"}]})
    out = ExtractiveGenerator().generate("my claim?", [], [], AskContext(account=snap.render({"claims"})))
    assert out.answer.startswith("Here is what I can see in your account") and "CLM-1" in out.answer


def test_llm_prompt_carries_account_block() -> None:
    from types import SimpleNamespace

    captured: dict[str, Any] = {}

    def create(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="ok"))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    AzureOpenAIGenerator(client, "d").generate("my claim?", [], [], AskContext(account="Your claims:\n- claimNo: CLM-1"))
    assert captured["messages"][0]["content"] == SYSTEM_PROMPT
    assert "Your account (this customer's own records):\nYour claims:\n- claimNo: CLM-1" in captured["messages"][-1]["content"]


# ---------- staff ----------


def test_staff_get_staff_articles_and_staff_prompt(client: Any, tokens: TokenFactory, generator: Any, account: Any) -> None:
    r = ask(client, "How do I approve a high value claim above 5 lakh?", h(tokens.staff(uuid.uuid4(), "CLAIMS_OFFICER")))
    assert r.status_code == 200
    titles = [s["title"] for s in r.json()["sources"]]
    assert any(t.startswith("Staff guide: processing claims") for t in titles), titles
    assert generator.contexts[-1].audience == "staff"
    assert account.tokens == []  # staff never get a customer's records through the assistant


@pytest.mark.parametrize("who", ["anonymous", "customer"])
def test_customers_never_see_staff_articles(client: Any, tokens: TokenFactory, who: str) -> None:
    headers = h(tokens.customer(uuid.uuid4())) if who == "customer" else {}
    r = ask(client, "How do I assign an application to another underwriter in the underwriting queue?", headers)
    assert all("Staff guide" not in s["title"] for s in r.json()["sources"])


def test_staff_prompt_selected() -> None:
    from types import SimpleNamespace

    captured: dict[str, Any] = {}

    def create(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="ok"))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    AzureOpenAIGenerator(client, "d").generate("how do I verify KYC?", [], [], AskContext(audience="staff"))
    assert captured["messages"][0]["content"] == STAFF_SYSTEM_PROMPT
    assert "Staff question: how do I verify KYC?" in captured["messages"][-1]["content"]

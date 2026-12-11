"""Customer Support Agent through POST /api/v1/ai/chat: grounded RAG answers, plan comparison, follow-ups, failures."""

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from agent_service.agents.support import NOT_VERIFIED_NOTE, UNAVAILABLE
from agent_service.models import AgentMessage, AgentRun
from insureflow_common.db import Database

from .conftest import FakeServices

Headers = Callable[..., dict[str, str]]


def ask(client: TestClient, headers: dict[str, str], message: str, conversation_id: str | None = None) -> Any:
    body: dict[str, Any] = {"message": message}
    if conversation_id:
        body["conversationId"] = conversation_id
    return client.post("/api/v1/ai/chat", json=body, headers=headers)


# ---------------------------------------------------------------- grounded answers and sources


def test_answer_is_grounded_with_page_sources(client: TestClient, as_user: Headers, services: FakeServices) -> None:
    r = ask(client, as_user(), "What does Family Shield cover for maternity?")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["agent"] == "customer_support"
    assert body["answer"] == "Grounded answer to: What does Family Shield cover for maternity?"
    assert body["verified"] is True and body["degraded"] is False
    assert body["sources"] == [
        {"kind": "document", "title": "Family Shield policy wording.pdf", "documentId": "d1", "page": 4, "planCode": "FAM-SHIELD"}
    ]
    assert "decisions are always made by InsureFlow staff" in body["disclaimer"]
    assert services.calls("product.test") == []  # no comparison asked: the catalogue is not called


def test_unanswerable_question_says_it_could_not_be_verified(client: TestClient, as_user: Headers, services: FakeServices) -> None:
    services.assistant_mode = "abstain"
    body = ask(client, as_user(), "Does my plan cover space tourism injuries?").json()
    assert body["verified"] is False
    assert body["sources"] == []
    assert body["answer"].startswith("I could not find sufficient information")
    assert NOT_VERIFIED_NOTE in body["answer"]


def test_the_users_own_token_is_forwarded_never_a_service_token(client: TestClient, as_user: Headers, services: FakeServices) -> None:
    headers = as_user()
    ask(client, headers, "How do I file a claim?")
    (call,) = services.calls("assistant.test")
    assert call.headers["authorization"] == headers["authorization"]


# ---------------------------------------------------------------- follow-up questions


def test_follow_up_continues_the_same_thread_here_and_in_the_assistant(
    client: TestClient, as_user: Headers, services: FakeServices, db: Database
) -> None:
    headers = as_user()
    first = ask(client, headers, "Tell me about renewal").json()
    second = ask(client, headers, "and the grace period?", first["conversationId"]).json()
    assert second["conversationId"] == first["conversationId"]
    import json

    sent = [json.loads(r.content) for r in services.calls("assistant.test")]
    assert "conversationId" not in sent[0]
    assert sent[1]["conversationId"] == str(services.next_assistant_conversation)  # assistant keeps its RAG context

    detail = client.get(f"/api/v1/ai/conversations/{first['conversationId']}", headers=headers).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]
    assert detail["messages"][1]["sources"][0]["page"] == 4
    assert detail["title"] == "Tell me about renewal"


# ---------------------------------------------------------------- plan comparison from the approved catalogue


def test_comparison_uses_only_catalogue_fields(client: TestClient, as_user: Headers, services: FakeServices) -> None:
    body = ask(client, as_user(), "Compare Family Shield Floater vs IND-HLT-01 for my parents").json()
    rows = body["data"]["planComparison"]
    assert [r["code"] for r in rows] == ["FAM-SHIELD", "IND-HLT-01"]
    assert rows[0]["coverage"] == ["Maternity"] and rows[0]["waitingPeriods"] == [{"condition": "Pre-existing diseases", "months": 36}]
    assert all("internalNotes" not in r for r in rows)  # allow-list: nothing else from the product record is forwarded
    assert {
        "kind": "product",
        "title": "Plan catalogue: Individual Health Secure",
        "documentId": None,
        "page": None,
        "planCode": "IND-HLT-01",
    } in body["sources"]
    assert body["verified"] is True
    compare = [r for r in services.calls("product.test") if r.url.path == "/api/v1/plans/compare"]
    assert len(compare) == 1


@pytest.mark.parametrize(
    "question",
    ["Compare FamilyShield-Floater and individual health secure", "family shield floater VS ind-hlt-01: which is better?"],
)
def test_plan_names_match_ignoring_spaces_hyphens_and_case(client: TestClient, as_user: Headers, question: str) -> None:
    body = ask(client, as_user(), question).json()
    assert [r["code"] for r in body["data"]["planComparison"]] == ["FAM-SHIELD", "IND-HLT-01"]


@pytest.mark.parametrize(
    "question",
    ["Compare Family Shield Floater with other plans", "Tell me about Family Shield Floater and IND-HLT-01"],
)
def test_no_comparison_unless_two_plans_and_a_compare_request(client: TestClient, as_user: Headers, question: str) -> None:
    body = ask(client, as_user(), question).json()
    assert "planComparison" not in body["data"]


def test_product_service_down_still_answers_without_comparison(client: TestClient, as_user: Headers, services: FakeServices) -> None:
    services.product_down = True
    r = ask(client, as_user(), "Compare FAM-SHIELD vs IND-HLT-01")
    assert r.status_code == 200
    assert r.json()["verified"] is True and "planComparison" not in r.json()["data"]


# ---------------------------------------------------------------- Azure / service failures: safe fallback


@pytest.mark.parametrize("mode", ["down", "timeout", "bad_json"])
def test_assistant_unavailable_gives_a_safe_answer_not_a_guess(
    client: TestClient, as_user: Headers, services: FakeServices, db: Database, mode: str
) -> None:
    services.assistant_mode = mode
    r = ask(client, as_user(), "What is the waiting period for pre-existing diseases?")
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == UNAVAILABLE
    assert body["verified"] is False and body["degraded"] is True and body["sources"] == []
    with db.session() as s:
        run = s.scalars(select(AgentRun)).one()
        assert (
            run.status == "DEGRADED" and run.steps[0]["tool"] == "assistant.chat" and run.steps[0]["status"] in ("unavailable", "invalid")
        )


def test_assistant_down_still_returns_catalogue_comparison(client: TestClient, as_user: Headers, services: FakeServices) -> None:
    services.assistant_mode = "down"
    body = ask(client, as_user(), "compare FAM-SHIELD and IND-HLT-01").json()
    assert body["degraded"] is True
    assert body["verified"] is True  # the table is catalogue data, still verified
    assert len(body["data"]["planComparison"]) == 2
    assert UNAVAILABLE in body["answer"]


@pytest.mark.parametrize(("mode", "code"), [("rate_limited", 429), ("forbidden", 403)])
def test_rejections_from_the_assistant_are_passed_on_and_logged(
    client: TestClient, as_user: Headers, services: FakeServices, db: Database, mode: str, code: int
) -> None:
    services.assistant_mode = mode
    r = ask(client, as_user(), "How do I renew?")
    assert r.status_code == code
    with db.session() as s:
        run = s.scalars(select(AgentRun)).one()
        assert run.status == "FAILED"
        assert s.scalars(select(AgentMessage)).all() == []  # nothing half-saved


# ---------------------------------------------------------------- run log


def test_every_request_is_logged_without_message_text(client: TestClient, as_user: Headers, db: Database) -> None:
    uid = uuid.uuid4()
    ask(client, as_user(uid), "Secret question about my diabetes cover")
    with db.session() as s:
        run = s.scalars(select(AgentRun)).one()
    assert run.user_id == uid and run.role == "CUSTOMER" and run.kind == "chat"
    assert run.route == ["customer_support"] and run.status == "OK"
    assert [st["tool"] for st in run.steps] == ["assistant.chat"]
    assert "diabetes" not in str(run.steps) and "diabetes" not in str(run.error)


# The real catalogue on the PC (names as the product team wrote them)
CATALOGUE = [
    ("IND-HLT-01", "CareFirst Individual"),
    ("CI-PLN-01", "CriticalGuard Lump Sum"),
    ("FAM-FLT-01", "FamilyShield Floater"),
    ("SNR-HLT-01", "SilverCare Senior"),
]


@pytest.mark.parametrize(
    ("question", "codes"),
    [
        ("compare carefirst and criticalguard", ["IND-HLT-01", "CI-PLN-01"]),
        ("Compare Care First vs Critical Guard", ["IND-HLT-01", "CI-PLN-01"]),
        ("familyshield or silvercare - which is better?", ["FAM-FLT-01", "SNR-HLT-01"]),
        ("compare the family plan and the senior plan", []),  # generic words never pick a plan
        ("compare health plans", []),
    ],
)
def test_plans_match_by_a_distinctive_word_of_their_name(question: str, codes: list[str]) -> None:
    from agent_service.tools.product import PlanRef, ProductTool

    plans = [PlanRef(id=c, code=c, name=n) for c, n in CATALOGUE]
    assert sorted(p.code for p in ProductTool.mentioned(question, plans)) == sorted(codes)


def test_compare_request_with_one_recognised_plan_lists_the_plans(client: TestClient, as_user: Headers) -> None:
    body = ask(client, as_user(), "Compare Family Shield Floater with other plans").json()
    assert "planComparison" not in body["data"]
    assert "name at least two of our plans: Family Shield Floater, Individual Health Secure" in body["answer"]

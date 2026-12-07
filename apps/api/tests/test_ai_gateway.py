"""The AI gateway and provider APIs end to end: real DB, real SDKs, fake HTTP transport."""

import uuid
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.ai import factory
from creatoros.ai.catalog import get_spec
from creatoros.ai.errors import (
    AIDisabledError,
    BudgetExceededError,
    ProviderAuthError,
    ProviderNotConfiguredError,
    ProviderOutputError,
)
from creatoros.ai.gateway import AIGateway
from creatoros.ai.providers.anthropic_llm import AnthropicLLM
from creatoros.ai.providers.openai_compat import OpenAICompatible
from creatoros.ai.types import ChatMessage
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.main import app
from creatoros.models import AIResponseCache, ProviderConfig, UsageRecord
from tests.ai_fakes import FakeHTTP, anthropic_error, anthropic_message, openai_chat
from tests.helpers import Account, signup


class Title(BaseModel):
    title: str


Fakes = dict[str, FakeHTTP]


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> Fakes:
    """Route every provider the factory builds through a per-provider fake transport."""
    table: Fakes = {}

    def build(
        provider_id: str, api_key: str | None, base_url: str | None, timeout: float | None = None
    ) -> Any:
        fake = table[provider_id]
        spec = get_spec(provider_id)
        if spec.kind == "anthropic":
            return AnthropicLLM(api_key, max_retries=0, http_client=fake.client())
        return OpenAICompatible(
            spec.id,
            spec.name,
            api_key or "not-required",
            base_url=base_url,
            structured_mode=spec.structured_mode,
            max_tokens_field=spec.max_tokens_field,
            max_retries=0,
            http_client=fake.client(),
        )

    monkeypatch.setattr(factory, "_build", build)
    return table


@pytest.fixture
def owner() -> Account:
    acct = signup(TestClient(app), "owner@example.com")
    r = acct.client.patch("/providers/settings", json={"ai_enabled": True}, headers=acct.headers)
    assert r.status_code == 200 and r.json()["ai_enabled"] is True
    return acct


def add_config(acct: Account, **body: Any) -> dict[str, Any]:
    payload = {
        "capability": "llm",
        "provider": "anthropic",
        "model": "claude-opus-5-5",
        "api_key": "sk-ant-workspace",
    } | body
    r = acct.client.post("/providers/configs", json=payload, headers=acct.headers)
    assert r.status_code == 201, r.text
    result: dict[str, Any] = r.json()
    return result


@pytest.fixture
def tenant_db(owner: Account) -> Iterator[Callable[[], Session]]:
    sessions: list[Session] = []

    def make() -> Session:
        s = get_sessionmaker()()
        set_tenant(s, uuid.UUID(owner.workspace_id))
        sessions.append(s)
        return s

    yield make
    for s in sessions:
        s.close()


def gateway(owner: Account, db: Session) -> AIGateway:
    return AIGateway(db, uuid.UUID(owner.workspace_id))


def ask(gw: AIGateway, **kw: Any) -> Any:
    return gw.generate(
        operation="test",
        messages=[ChatMessage(role="user", content="Name it")],
        output=Title,
        max_tokens=1000,
        **kw,
    )


def usage_rows(db: Session) -> list[UsageRecord]:
    db.expire_all()
    return list(db.scalars(select(UsageRecord).order_by(UsageRecord.created_at)))


def test_successful_call_records_tokens_and_cost(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner)
    fakes["anthropic"] = FakeHTTP(
        lambda r: anthropic_message(
            '{"title":"Hi"}', input_tokens=1000, output_tokens=500, cache_read=2000
        )
    )
    db = tenant_db()
    gen = ask(gateway(owner, db))
    assert gen.parsed == Title(title="Hi")
    # Opus 5.5: $4/MTok in, $20/MTok out, $0.20/MTok cache read
    expected = Decimal("0.004") + Decimal("0.010") + Decimal("0.0004")
    assert gen.cost_usd == expected
    (row,) = usage_rows(db)
    assert (row.provider, row.model, row.capability, row.operation) == (
        "anthropic",
        "claude-opus-5-5",
        "llm",
        "test",
    )
    assert (row.input_tokens, row.output_tokens, row.cached_input_tokens) == (1000, 500, 2000)
    assert row.cost_usd_estimate == expected and row.succeeded and not row.cache_hit
    assert row.provider_request_id == "req_test123" and row.latency_ms is not None
    # The workspace's own key was used, never logged or returned.
    assert fakes["anthropic"].requests[0].headers["authorization"] == "Bearer sk-ant-workspace"


def test_ai_disabled_blocks_calls(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner)
    owner.client.patch("/providers/settings", json={"ai_enabled": False}, headers=owner.headers)
    fakes["anthropic"] = FakeHTTP(lambda r: anthropic_message("{}"))
    db = tenant_db()
    with pytest.raises(AIDisabledError):
        ask(gateway(owner, db))
    assert fakes["anthropic"].requests == [] and usage_rows(db) == []


def test_new_workspaces_have_ai_off() -> None:
    acct = signup(TestClient(app), "new@example.com")
    r = acct.client.get("/providers/settings", headers=acct.headers)
    assert r.json() == {
        "ai_enabled": False,
        "monthly_ai_budget_usd": None,
        "month_to_date_cost_usd": "0",
    }


def test_no_provider_configured(owner: Account, tenant_db: Callable[[], Session]) -> None:
    with pytest.raises(ProviderNotConfiguredError):
        ask(gateway(owner, tenant_db()))


def test_cache_hit_skips_the_provider(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner)
    fakes["anthropic"] = FakeHTTP(lambda r: anthropic_message('{"title":"Hi"}'))
    db = tenant_db()
    first = ask(gateway(owner, db), cache=True)
    second = ask(gateway(owner, db), cache=True)
    assert len(fakes["anthropic"].requests) == 1
    assert not first.cache_hit and second.cache_hit and second.parsed == Title(title="Hi")
    rows = usage_rows(db)
    assert [r.cache_hit for r in rows] == [False, True]
    assert rows[1].cost_usd_estimate == 0 and rows[1].input_tokens is None
    assert db.scalar(select(AIResponseCache.hit_count)) == 1
    # Different inputs miss the cache.
    gateway(owner, db).generate(
        operation="test",
        messages=[ChatMessage(role="user", content="x")],
        output=Title,
        max_tokens=1000,
        cache=True,
    )
    assert len(fakes["anthropic"].requests) == 2


def test_budget_is_checked_before_the_call(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner)
    fakes["anthropic"] = FakeHTTP(lambda r: anthropic_message('{"title":"Hi"}'))
    r = owner.client.patch(
        "/providers/settings", json={"monthly_ai_budget_usd": "0.03"}, headers=owner.headers
    )
    assert r.json()["monthly_ai_budget_usd"] == "0.03"
    db = tenant_db()
    ask(gateway(owner, db))  # costs $0.014; worst-case estimate for 1000 output tokens is ~$0.02
    with pytest.raises(BudgetExceededError, match="monthly AI budget"):
        ask(gateway(owner, db))
    assert len(fakes["anthropic"].requests) == 1
    settings = owner.client.get("/providers/settings", headers=owner.headers).json()
    assert Decimal(settings["month_to_date_cost_usd"]) == Decimal("0.014")


def test_budget_refuses_models_without_a_price(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner, provider="groq", model="some-model", api_key="gsk-test")
    owner.client.patch(
        "/providers/settings", json={"monthly_ai_budget_usd": "5"}, headers=owner.headers
    )
    fakes["groq"] = FakeHTTP(lambda r: openai_chat('{"title":"Hi"}'))
    with pytest.raises(BudgetExceededError, match="No price is configured"):
        ask(gateway(owner, tenant_db()))
    assert fakes["groq"].requests == []


def test_unknown_price_without_budget_records_unknown_cost(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner, provider="groq", model="some-model", api_key="gsk-test")
    fakes["groq"] = FakeHTTP(lambda r: openai_chat('{"title":"Hi"}'))
    db = tenant_db()
    gen = ask(gateway(owner, db))
    assert gen.cost_usd is None
    (row,) = usage_rows(db)
    assert row.cost_usd_estimate is None and row.input_tokens == 120
    summary = owner.client.get("/usage/summary", headers=owner.headers).json()
    assert summary["calls_with_unknown_cost"] == 1
    assert summary["total_cost_usd_estimate"] == "0"


def test_failed_calls_are_recorded(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner)
    fakes["anthropic"] = FakeHTTP(lambda r: anthropic_error(401, "authentication_error"))
    db = tenant_db()
    with pytest.raises(ProviderAuthError):
        ask(gateway(owner, db))
    (row,) = usage_rows(db)
    assert not row.succeeded and row.error_type == "ProviderAuthError"
    assert row.cost_usd_estimate is None


def test_invalid_structured_output_is_rejected_but_billed(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner)
    fakes["anthropic"] = FakeHTTP(lambda r: anthropic_message('{"wrong": 1}'))
    db = tenant_db()
    with pytest.raises(ProviderOutputError, match="expected format"):
        ask(gateway(owner, db))
    (row,) = usage_rows(db)
    assert row.succeeded and row.cost_usd_estimate is not None  # tokens were still spent


def test_refusal_is_an_error(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner)
    fakes["anthropic"] = FakeHTTP(lambda r: anthropic_message("", stop_reason="refusal"))
    with pytest.raises(ProviderOutputError, match="declined"):
        ask(gateway(owner, tenant_db()))


def test_fallback_usage_is_priced_per_model(
    owner: Account, tenant_db: Callable[[], Session], fakes: Fakes
) -> None:
    add_config(owner, model="claude-sonnet-5-5")
    iterations = [
        {
            "type": "message",
            "model": "claude-sonnet-5-5",
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
        {
            "type": "fallback_message",
            "model": "claude-opus-5-5",
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    ]
    fakes["anthropic"] = FakeHTTP(
        lambda r: anthropic_message(
            '{"title":"Hi"}', model="claude-opus-5-5", iterations=iterations
        )
    )
    gen = ask(gateway(owner, tenant_db()))
    assert gen.result.served_by_fallback
    assert gen.cost_usd == Decimal("2") + Decimal("4")  # sonnet input + opus input, 1 MTok each


def test_platform_key_is_never_sent_to_a_workspace_url(
    owner: Account,
    tenant_db: Callable[[], Session],
    fakes: Fakes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CREATOROS_GROQ_API_KEY", "platform-secret")
    cfg = add_config(
        owner, provider="groq", model="m", api_key=None, base_url="http://attacker.internal:9999/v1"
    )
    with pytest.raises(ProviderNotConfiguredError, match="No API key"):
        gateway(owner, tenant_db()).resolve("llm")
    # With the preset URL the platform key is used.
    owner.client.patch(
        f"/providers/configs/{cfg['id']}", json={"base_url": None}, headers=owner.headers
    )
    resolved = gateway(owner, tenant_db()).resolve("llm")
    assert resolved.api_key == "platform-secret"
    assert resolved.base_url == "https://api.groq.com/openai/v1"


def test_keyless_custom_endpoint_gets_no_platform_key(
    owner: Account, tenant_db: Callable[[], Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CREATOROS_CUSTOM_API_KEY", "platform-secret")
    add_config(
        owner, provider="custom", model="m", api_key=None, base_url="http://my-server.internal/v1"
    )
    resolved = gateway(owner, tenant_db()).resolve("llm")
    assert resolved.api_key is None and resolved.base_url == "http://my-server.internal/v1"


def test_config_api_never_returns_keys_and_stores_them_encrypted(owner: Account) -> None:
    cfg = add_config(owner, api_key="sk-ant-very-secret")
    listing = owner.client.get("/providers/configs", headers=owner.headers)
    assert "sk-ant-very-secret" not in listing.text
    assert listing.json()[0]["has_api_key"] is True and listing.json()[0]["id"] == cfg["id"]
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(owner.workspace_id))
        stored = db.get(ProviderConfig, uuid.UUID(cfg["id"]))
        assert stored is not None and stored.encrypted_api_key is not None
        assert b"very-secret" not in stored.encrypted_api_key
    r = owner.client.patch(
        f"/providers/configs/{cfg['id']}", json={"clear_api_key": True}, headers=owner.headers
    )
    assert r.json()["has_api_key"] is False


def test_config_validation(owner: Account) -> None:
    def post(**body: Any) -> int:
        payload = {"capability": "llm", "provider": "anthropic", "model": "m"} | body
        r = owner.client.post("/providers/configs", json=payload, headers=owner.headers)
        return r.status_code

    assert post(provider="nope") == 400
    assert post(capability="embedding") == 400  # Anthropic has no embeddings API
    assert post(base_url="https://example.com/v1") == 400  # first-party SDKs: no custom URL
    assert post(provider="custom") == 400  # custom endpoint needs a base URL
    assert post(provider="custom", base_url="ftp://x/v1") == 400
    assert post(provider="custom", base_url="https://user:pw@example.com/v1") == 400
    assert post(provider="ollama") == 201


def test_only_one_default_per_capability(owner: Account) -> None:
    a = add_config(owner)
    b = add_config(owner, model="claude-sonnet-5-5")
    configs = {
        c["id"]: c for c in owner.client.get("/providers/configs", headers=owner.headers).json()
    }
    assert configs[b["id"]]["is_default"] and not configs[a["id"]]["is_default"]


def test_only_owners_manage_providers(owner: Account) -> None:
    cfg = add_config(owner)
    other = signup(TestClient(app), "other@example.com")
    # Invitations don't exist yet, so demote the owner to editor directly to test role gating.
    from creatoros.models import Membership, Role

    with get_sessionmaker()() as db:
        m = db.scalar(
            select(Membership).where(Membership.workspace_id == uuid.UUID(owner.workspace_id))
        )
        assert m is not None
        m.role = Role.EDITOR
        db.commit()
    llm = {"capability": "llm", "provider": "anthropic", "model": "m"}
    for method, path, body in (
        ("POST", "/providers/configs", llm),
        ("PATCH", f"/providers/configs/{cfg['id']}", {"model": "x"}),
        ("DELETE", f"/providers/configs/{cfg['id']}", None),
        ("POST", f"/providers/configs/{cfg['id']}/test", None),
        ("PATCH", "/providers/settings", {"monthly_ai_budget_usd": "1000"}),
    ):
        r = owner.client.request(method, path, json=body, headers=owner.headers)
        assert r.status_code == 403, (method, path, r.text)
    assert owner.client.get("/providers/configs", headers=owner.headers).status_code == 200
    assert other.client.get("/providers/catalog", headers=other.headers).status_code == 200


def test_provider_test_job_end_to_end(owner: Account, fakes: Fakes) -> None:
    cfg = add_config(owner)

    def respond(request: httpx2.Request) -> httpx2.Response:
        # Echo back the random word the check prompt asks for.
        import json
        import re

        content = json.loads(request.content)["messages"][0]["content"]
        word = re.search(r'exactly the word "([0-9a-f]+)"', content)
        assert word is not None
        return anthropic_message(
            f'{{"ok": true, "echo": "{word.group(1)}"}}', input_tokens=50, output_tokens=20
        )

    fakes["anthropic"] = FakeHTTP(respond)
    r = owner.client.post(f"/providers/configs/{cfg['id']}/test", headers=owner.headers)
    assert r.status_code == 202
    job = owner.client.get(f"/jobs/{r.json()['job_id']}", headers=owner.headers).json()
    assert job["status"] == "succeeded", job
    assert job["output"]["model"] == "claude-opus-5-5"
    assert job["output"]["cost_usd_estimate"] == "0.000600"  # 50*$4 + 20*$20 per MTok
    assert job["output"]["prompt"].startswith("provider_check@v1:")
    summary = owner.client.get("/usage/summary", headers=owner.headers).json()
    (group,) = summary["groups"]
    assert (group["calls"], group["input_tokens"], group["output_tokens"]) == (1, 50, 20)
    assert summary["total_cost_usd_estimate"] == "0.000600"


def test_provider_test_job_reports_bad_key(owner: Account, fakes: Fakes) -> None:
    cfg = add_config(owner)
    fakes["anthropic"] = FakeHTTP(lambda r: anthropic_error(401, "authentication_error"))
    r = owner.client.post(f"/providers/configs/{cfg['id']}/test", headers=owner.headers)
    job = owner.client.get(f"/jobs/{r.json()['job_id']}", headers=owner.headers).json()
    assert job["status"] == "failed" and "rejected the API key" in job["error"]["message"]

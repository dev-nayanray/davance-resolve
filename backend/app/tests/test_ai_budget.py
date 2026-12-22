"""Phase 5: the monthly spending limit for a real AI provider."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import BaseModel

from app.ai import budget
from app.ai.client import BudgetedProvider, LLMConfigurationError, LLMProvider, LLMResult
from app.db.models import AIUsageEntry

PRICE = (10.0, 30.0)  # dollars per million tokens


class Out(BaseModel):
    text: str = ""


class Paid(LLMProvider):
    name = "paid-test"

    def __init__(self, *, tokens=(1000, 500), ok=True, raises=None, delay=0.0):
        self.tokens, self.ok, self.raises, self.delay, self.calls = tokens, ok, raises, delay, 0

    def structured(self, system_prompt, user_prompt, output_model, images=None, facts=None, max_tokens=2048, temperature=0.2):
        import time

        self.calls += 1
        time.sleep(self.delay)
        if self.raises:
            raise self.raises
        cost = budget.cost_of(*self.tokens, PRICE)
        return LLMResult(ok=self.ok, output=output_model() if self.ok else None, error=None if self.ok else "HTTP 400: bad",
                         prompt_tokens=self.tokens[0], completion_tokens=self.tokens[1], cost_usd=cost, provider=self.name, model="m1")


def _call(provider, max_tokens=1000):
    return provider.structured("system", "user", Out, facts={"a": 1}, max_tokens=max_tokens)


def _rows(db):
    db.expire_all()
    return db.query(AIUsageEntry).order_by(AIUsageEntry.id).all()


def test_every_paid_call_is_reserved_then_settled_at_its_real_cost(db):
    inner = Paid()
    provider = BudgetedProvider(inner, "m1", PRICE, limit_usd=1.0)
    with budget.ai_purpose("A10", "project-1"):
        result = _call(provider)
    assert result.ok and result.cost_usd == pytest.approx(0.025)
    [row] = _rows(db)
    assert (row.status, row.purpose, row.project_id, row.provider, row.model) == ("OK", "A10", "project-1", "paid-test", "m1")
    assert row.cost_usd == pytest.approx(0.025) and row.estimated_usd >= 1000 * 30 / 1e6  # a full-length answer is reserved
    assert (row.prompt_tokens, row.completion_tokens) == (1000, 500)


def test_a_call_that_could_pass_the_limit_is_not_sent(db):
    inner = Paid()
    provider = BudgetedProvider(inner, "m1", PRICE, limit_usd=0.10)
    results = [_call(provider) for _ in range(5)]
    sent = [r for r in results if r.ok]
    refused = [r for r in results if not r.ok]
    assert inner.calls == len(sent) and refused
    assert all(r.error.startswith("ai_budget: the monthly AI limit is $0.10") for r in refused)
    rows = _rows(db)
    assert {r.status for r in rows} == {"OK", "REFUSED"}
    assert budget.month_spent(db) <= 0.10
    assert sum(r.status == "REFUSED" for r in rows) == len(refused)


def test_calls_at_the_same_moment_cannot_both_slip_past_the_limit(db):
    inner = Paid(delay=0.2)
    estimate = budget.estimate_cost(PRICE, "system", "user", Out, {"a": 1}, None, 1000)
    provider = BudgetedProvider(inner, "m1", PRICE, limit_usd=estimate * 1.5)  # room for one call, not two
    results = []
    threads = [threading.Thread(target=lambda: results.append(_call(provider))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert inner.calls == 1 and sum(r.ok for r in results) == 1


def test_failed_calls_count_and_a_call_without_an_answer_keeps_its_estimate(db):
    provider = BudgetedProvider(Paid(ok=False), "m1", PRICE, limit_usd=5.0)
    assert not _call(provider).ok
    provider = BudgetedProvider(Paid(raises=TimeoutError("read timeout")), "m1", PRICE, limit_usd=5.0)
    with pytest.raises(TimeoutError):
        _call(provider)
    failed_answer, no_answer = _rows(db)
    assert failed_answer.status == "FAILED" and failed_answer.cost_usd == pytest.approx(0.025)
    assert no_answer.status == "FAILED" and no_answer.cost_usd == pytest.approx(no_answer.estimated_usd)
    assert "read timeout" in no_answer.error


def test_calls_in_flight_count_and_last_month_does_not(db):
    db.add_all([
        AIUsageEntry(provider="p", model="m", purpose="x", status="RESERVED", estimated_usd=0.30, cost_usd=0.0),
        AIUsageEntry(provider="p", model="m", purpose="x", status="OK", estimated_usd=0.5, cost_usd=0.20),
        AIUsageEntry(provider="p", model="m", purpose="x", status="REFUSED", estimated_usd=9.0, cost_usd=0.0),
        AIUsageEntry(provider="p", model="m", purpose="x", status="OK", estimated_usd=1, cost_usd=7.0,
                     created_at=budget.month_start() - timedelta(seconds=1)),
    ])
    db.commit()
    assert budget.month_spent(db) == pytest.approx(0.50)
    summary = budget.month_summary(db, 1.0)
    assert (summary["calls"], summary["refused"], summary["in_flight"], summary["failed"]) == (2, 1, 1, 0)
    assert summary["spent_usd"] == pytest.approx(0.50) and summary["limit_usd"] == 1.0


def test_month_starts_on_the_first_in_utc():
    assert budget.month_start(datetime(2026, 12, 22, 3, 0, tzinfo=timezone(timedelta(hours=6)))) == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert budget.month_start(datetime(2027, 1, 1, 2, 0, tzinfo=timezone(timedelta(hours=6)))) == datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("env,message", [
    ({"LLM_API_KEY": ""}, "LLM_API_KEY is empty"),
    ({"LLM_API_KEY": "sk-x", "AI_MONTHLY_LIMIT_USD": "0"}, "AI_MONTHLY_LIMIT_USD"),
    ({"LLM_API_KEY": "sk-x", "AI_MONTHLY_LIMIT_USD": "20", "LLM_MODEL": "some-new-model"}, "no price is known"),
])
def test_a_real_provider_does_not_start_without_key_limit_and_price(monkeypatch, env, message):
    from app.ai import client as ai_client
    from app.config import get_settings

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    ai_client.reset_llm()
    try:
        with pytest.raises(LLMConfigurationError, match=message):
            ai_client.get_llm()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        ai_client.reset_llm()


def test_with_key_limit_and_price_the_provider_is_wrapped_in_the_limit(monkeypatch):
    from app.ai import client as ai_client
    from app.config import get_settings

    for key, value in {"LLM_PROVIDER": "openai", "LLM_API_KEY": "sk-x", "AI_MONTHLY_LIMIT_USD": "20", "LLM_MODEL": "new-model",
                       "LLM_PRICE_INPUT_PER_MTOK": "1.5", "LLM_PRICE_OUTPUT_PER_MTOK": "6"}.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    ai_client.reset_llm()
    try:
        provider = ai_client.get_llm()
        assert isinstance(provider, BudgetedProvider) and provider._limit == 20.0 and provider._price == (1.5, 6.0)
        assert provider._inner._compute_cost(1_000_000, 1_000_000) == pytest.approx(7.5)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        ai_client.reset_llm()


def test_an_agent_over_the_limit_falls_back_to_its_rules_with_a_warning(db, monkeypatch):
    from app.agents.a10_real import A10Real
    from app.ai import client as ai_client

    monkeypatch.setattr(ai_client, "_client", BudgetedProvider(Paid(), "m1", PRICE, limit_usd=0.000001))
    result = A10Real().run({"project_id": None, "brief": {"name": "Sendai", "type": "documentary"}})
    assert result.ok and result.cost_usd == 0
    assert any("monthly AI limit" in w for w in result.output_json["warnings"])
    assert [r.status for r in _rows(db)] == ["REFUSED"] and _rows(db)[0].purpose == "A10"


def test_cost_page_shows_the_month(client, db, owner_token):
    db.add(AIUsageEntry(provider="openai", model="gpt-4o-mini", purpose="research", status="OK", estimated_usd=0.2, cost_usd=0.05))
    db.commit()
    data = client.get("/dashboard/costs", headers={"Authorization": f"Bearer {owner_token[0]}"}).json()["ai_month"]
    assert data["spent_usd"] == pytest.approx(0.05) and data["calls"] == 1 and data["provider"] == "mock"
    assert data["by_model"][0]["label"] == "openai / gpt-4o-mini"

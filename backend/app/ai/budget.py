"""The monthly spending limit for a real AI provider.

Every call to a paid provider is written to the `ai_usage` ledger twice: before it is sent, with
an estimate of its highest possible cost (RESERVED), and after, with what it really cost (OK or
FAILED). A call whose estimate would take the month past `AI_MONTHLY_LIMIT_USD` is not sent; it
is written as REFUSED and the caller gets an error, so the agent falls back to its built-in rules.

The month's total counts settled costs plus the estimates of calls still in flight, and the check
and the reservation happen under a lock (a PostgreSQL advisory lock across processes, a thread lock
within one), so two calls at the same moment cannot both slip past the limit.

When a call fails without saying what it used (a timeout, a dropped connection), its estimate is
kept as its cost: the limit errs on the side of spending less.
"""
from __future__ import annotations

import json
import math
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple, Type

from pydantic import BaseModel
from sqlalchemy import case, func, text

# Prices per million tokens (input, output), US dollars. A model that is not here needs
# LLM_PRICE_INPUT_PER_MTOK and LLM_PRICE_OUTPUT_PER_MTOK, or the provider will not start.
KNOWN_PRICES: Dict[str, Tuple[float, float]] = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4-turbo": (10.00, 30.00),
    "gpt-4": (30.00, 60.00),
    "gpt-3.5-turbo": (0.50, 1.50),
}

CHARS_PER_TOKEN = 3.5  # on the low side, so the estimate is on the high side
TOKENS_PER_IMAGE = 1500
_LOCK_KEY = 5_042_026  # any fixed number; only this module takes this advisory lock
_thread_lock = threading.Lock()

_purpose: ContextVar[Tuple[str, Optional[str]]] = ContextVar("ai_purpose", default=("unknown", None))


class BudgetExceeded(RuntimeError):
    """The call was not sent: it could take the month past the spending limit."""


@contextmanager
def ai_purpose(purpose: str, project_id: Optional[str] = None) -> Iterator[None]:
    """Label the AI calls made inside the block (agent id or "research", and the project)."""
    token = _purpose.set((purpose or "unknown", project_id))
    try:
        yield
    finally:
        _purpose.reset(token)


def price_for(model: str, settings: Any) -> Optional[Tuple[float, float]]:
    """(input, output) dollars per million tokens, or None when the price is not known."""
    if settings.LLM_PRICE_INPUT_PER_MTOK > 0 and settings.LLM_PRICE_OUTPUT_PER_MTOK > 0:
        return settings.LLM_PRICE_INPUT_PER_MTOK, settings.LLM_PRICE_OUTPUT_PER_MTOK
    return KNOWN_PRICES.get(model)


def cost_of(prompt_tokens: int, completion_tokens: int, price: Tuple[float, float]) -> float:
    return prompt_tokens / 1_000_000 * price[0] + completion_tokens / 1_000_000 * price[1]


def month_start(now: Optional[datetime] = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.astimezone(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def estimate_cost(
    price: Tuple[float, float],
    system_prompt: str,
    user_prompt: str,
    output_model: Type[BaseModel],
    facts: Optional[Dict[str, Any]],
    images: Optional[List[str]],
    max_tokens: int,
) -> float:
    """The most a call can cost: everything it sends, plus a full-length answer."""
    sent = system_prompt + user_prompt + json.dumps(output_model.model_json_schema(), default=str)
    sent += json.dumps(facts or {}, default=str)
    prompt_tokens = math.ceil(len(sent) / CHARS_PER_TOKEN) + TOKENS_PER_IMAGE * len(images or [])
    return cost_of(prompt_tokens, max_tokens, price)


def _session():
    from app.db.base import SessionLocal

    return SessionLocal()


def month_spent(db, start: Optional[datetime] = None) -> float:
    """Settled costs plus the estimates of calls still in flight, this calendar month."""
    from app.db.models import AIUsageEntry

    amount = case((AIUsageEntry.status == "RESERVED", AIUsageEntry.estimated_usd), else_=AIUsageEntry.cost_usd)
    total = (
        db.query(func.coalesce(func.sum(amount), 0.0))
        .filter(AIUsageEntry.created_at >= (start or month_start()), AIUsageEntry.status.in_(("RESERVED", "OK", "FAILED")))
        .scalar()
    )
    return float(total or 0.0)


def reserve(provider: str, model: str, estimate: float, limit: float) -> int:
    """Record the call as in flight and return its ledger id, or raise BudgetExceeded."""
    from app.db.models import AIUsageEntry

    purpose, project_id = _purpose.get()
    with _thread_lock:
        db = _session()
        try:
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})
            spent = month_spent(db)
            if spent + estimate > limit:
                reason = (
                    f"the monthly AI limit is ${limit:.2f}; ${spent:.4f} is used or in flight, "
                    f"and this call could cost up to ${estimate:.4f}"
                )
                db.add(AIUsageEntry(
                    provider=provider, model=model, purpose=purpose, project_id=project_id,
                    status="REFUSED", estimated_usd=estimate, cost_usd=0.0, error=reason,
                ))
                db.commit()
                raise BudgetExceeded(reason)
            entry = AIUsageEntry(
                provider=provider, model=model, purpose=purpose, project_id=project_id,
                status="RESERVED", estimated_usd=estimate, cost_usd=0.0,
            )
            db.add(entry)
            db.commit()
            return entry.id
        finally:
            db.close()


def settle(entry_id: int, *, ok: bool, cost: float, prompt_tokens: int = 0, completion_tokens: int = 0,
           error: Optional[str] = None) -> None:
    from app.db.models import AIUsageEntry

    db = _session()
    try:
        entry = db.get(AIUsageEntry, entry_id)
        if entry is None:
            return
        entry.status = "OK" if ok else "FAILED"
        entry.cost_usd = cost
        entry.prompt_tokens = prompt_tokens
        entry.completion_tokens = completion_tokens
        entry.error = (error or None) and error[:2000]
        db.commit()
    finally:
        db.close()


def month_summary(db, limit: float) -> Dict[str, Any]:
    """What the Cost page shows for the current month."""
    from app.db.models import AIUsageEntry

    start = month_start()
    rows = db.query(AIUsageEntry).filter(AIUsageEntry.created_at >= start).all()
    by_model: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        line = by_model.setdefault(f"{row.provider} / {row.model}", {"label": f"{row.provider} / {row.model}", "calls": 0, "failed": 0, "refused": 0, "cost_usd": 0.0})
        if row.status == "REFUSED":
            line["refused"] += 1
            continue
        line["calls"] += 1
        line["failed"] += row.status == "FAILED"
        line["cost_usd"] += row.estimated_usd if row.status == "RESERVED" else row.cost_usd
    sent = [r for r in rows if r.status != "REFUSED"]
    return {
        "month_start": start.isoformat(),
        "limit_usd": limit,
        "spent_usd": month_spent(db, start),
        "calls": len(sent),
        "failed": sum(r.status == "FAILED" for r in sent),
        "refused": sum(r.status == "REFUSED" for r in rows),
        "in_flight": sum(r.status == "RESERVED" for r in rows),
        "by_model": sorted(by_model.values(), key=lambda line: -line["cost_usd"]),
    }

"""Cost estimates from the operator-managed price table. Unknown prices give None, not guesses."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.ai.catalog import ProviderSpec
from creatoros.ai.types import TokenUsage
from creatoros.models import ModelPrice

MTOK = Decimal(1_000_000)
ZERO = Decimal(0)


@dataclass(frozen=True)
class Price:
    input: Decimal
    output: Decimal
    cache_read: Decimal | None
    cache_write: Decimal | None
    long_context_threshold: int | None = None
    long_input: Decimal | None = None
    long_output: Decimal | None = None


FREE = Price(ZERO, ZERO, ZERO, ZERO)


def price_for(db: Session, spec: ProviderSpec, model: str) -> Price | None:
    if spec.local:
        return FREE
    row = db.scalar(
        select(ModelPrice)
        .where(
            ModelPrice.provider == spec.id,
            ModelPrice.model == model,
            ModelPrice.effective_from <= datetime.now(UTC),
        )
        .order_by(ModelPrice.effective_from.desc())
        .limit(1)
    )
    if row is None:
        return None
    return Price(
        row.input_usd_per_mtok,
        row.output_usd_per_mtok,
        row.cache_read_usd_per_mtok,
        row.cache_write_usd_per_mtok,
        row.long_context_threshold_tokens,
        row.long_context_input_usd_per_mtok,
        row.long_context_output_usd_per_mtok,
    )


def usage_cost(usage: TokenUsage, price: Price) -> Decimal | None:
    input_rate, output_rate = price.input, price.output
    if price.long_context_threshold and usage.prompt_tokens > price.long_context_threshold:
        if price.long_input is None or price.long_output is None:
            return None
        input_rate, output_rate = price.long_input, price.long_output
    cost = usage.input_tokens * input_rate + usage.output_tokens * output_rate
    for tokens, rate in (
        (usage.cached_input_tokens, price.cache_read),
        (usage.cache_write_tokens, price.cache_write),
    ):
        if tokens:
            if rate is None:
                return None
            cost += tokens * rate
    return cost / MTOK


def estimate_max_cost(prompt_chars: int, max_tokens: int, price: Price) -> Decimal:
    """Upper-bound estimate used for budget checks before a call (~3 chars per token)."""
    prompt_tokens = prompt_chars // 3 + 1
    input_rate, output_rate = price.input, price.output
    if price.long_context_threshold and prompt_tokens > price.long_context_threshold:
        input_rate = price.long_input or input_rate
        output_rate = price.long_output or output_rate
    return (prompt_tokens * input_rate + max_tokens * output_rate) / MTOK

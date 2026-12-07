import secrets
import uuid
from typing import Any

from pydantic import BaseModel

from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.prompts import load_prompt


class ProviderCheck(BaseModel):
    ok: bool
    echo: str


def _money(value: Any) -> str | None:
    return None if value is None else f"{value:.6f}"


@job_handler("ai.provider_test", queue="ai", max_retries=2, soft_time_limit_seconds=300)
def provider_test(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Make one small real call through a provider config: proves key, model and output
    parsing work end to end. Costs a few tokens, which are recorded like any other call."""
    config_id = uuid.UUID(str(params["config_id"]))
    capability = params.get("capability")
    gateway = AIGateway(ctx.db, ctx.workspace_id, job_id=ctx.job_id, config_id=config_id)
    ctx.progress(0.1, step="calling provider")
    if capability == "llm":
        prompt = load_prompt("provider_check", "v1")
        word = secrets.token_hex(4)
        gen = gateway.generate(
            operation="provider_test",
            prompt=prompt,
            messages=[ChatMessage(role="user", content=prompt.render(word=word))],
            output=ProviderCheck,
            max_tokens=2048,
        )
        assert gen.parsed is not None
        if not gen.parsed.ok or gen.parsed.echo != word:
            raise JobError("The model answered, but did not follow the structured-output check.")
        return {
            "capability": "llm",
            "model": gen.result.model,
            "input_tokens": gen.result.total("input_tokens"),
            "output_tokens": gen.result.total("output_tokens"),
            "cost_usd_estimate": _money(gen.cost_usd),
            "served_by_fallback": gen.result.served_by_fallback,
            "prompt": prompt.ref,
        }
    if capability == "embedding":
        emb = gateway.embed(operation="provider_test", texts=["CreatorOS connectivity check"])
        vectors = emb.result.vectors
        if not vectors or not vectors[0]:
            raise JobError("The provider returned no embedding.")
        return {
            "capability": "embedding",
            "model": emb.result.model,
            "dimensions": len(vectors[0]),
            "cost_usd_estimate": _money(emb.cost_usd),
        }
    raise JobError(f"Provider tests are not available for {capability!r} yet.")

"""The single path for AI calls: enablement, provider resolution, cache, budget, the call,
usage/cost recording, and output validation."""

import hashlib
import json
import logging
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from creatoros.ai import factory, pricing
from creatoros.ai.catalog import ProviderSpec, get_spec, platform_key_env
from creatoros.ai.crypto import decrypt_secret
from creatoros.ai.errors import (
    AIDisabledError,
    BudgetExceededError,
    ProviderNotConfiguredError,
    ProviderOutputError,
)
from creatoros.ai.net import UnsafeURLError, validate_base_url
from creatoros.ai.schema import strict_json_schema
from creatoros.ai.types import (
    ChatMessage,
    EmbeddingRequest,
    EmbeddingResult,
    LLMRequest,
    LLMResult,
    TokenUsage,
    TranscriptionRequest,
    TranscriptionResult,
)
from creatoros.config import get_settings
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.jobs.errors import JobError, RetryableJobError
from creatoros.models import AIResponseCache, ProviderConfig, UsageRecord, Workspace
from creatoros.prompts import Prompt

log = logging.getLogger(__name__)
Capability = Literal["llm", "embedding", "transcription"]
AI_CAPABILITIES = ("llm", "embedding", "transcription", "image")


@dataclass(frozen=True)
class ResolvedProvider:
    spec: ProviderSpec
    model: str
    api_key: str | None
    base_url: str | None
    config_id: uuid.UUID | None


@dataclass(frozen=True)
class Generation[T: BaseModel]:
    result: LLMResult
    parsed: T | None
    cost_usd: Decimal | None
    cache_hit: bool


@dataclass(frozen=True)
class Embedding:
    result: EmbeddingResult
    cost_usd: Decimal | None


@dataclass(frozen=True)
class Transcription:
    result: TranscriptionResult
    provider: ResolvedProvider
    cost_usd: Decimal | None


class AIGateway:
    def __init__(
        self,
        db: Session,
        workspace_id: uuid.UUID,
        *,
        job_id: uuid.UUID | None = None,
        config_id: uuid.UUID | None = None,
    ):
        self.db = db
        self.workspace_id = workspace_id
        self.job_id = job_id
        self.config_id = config_id  # pin one config (e.g. a provider test); default otherwise

    # --- public API ---

    def generate[T: BaseModel](
        self,
        *,
        operation: str,
        messages: list[ChatMessage],
        system: str | None = None,
        prompt: Prompt | None = None,
        output: type[T] | None = None,
        max_tokens: int = 4096,
        effort: str | None = None,
        temperature: float | None = None,
        cache: bool = False,
    ) -> Generation[T]:
        self._require_enabled()
        provider = self.resolve("llm")
        request = LLMRequest(
            model=provider.model,
            messages=tuple(messages),
            system=system,
            max_tokens=max_tokens,
            temperature=temperature,
            effort=effort,
            json_schema=strict_json_schema(output) if output else None,
            schema_name=output.__name__ if output else "output",
        )
        key = self._cache_key(provider, request, prompt) if cache else None
        if key:
            cached = self._cache_get(key)
            if cached is not None:
                self._record(provider, "llm", operation, cached.model, cache_hit=True)
                return Generation(cached, _parse(cached, output), Decimal(0), cache_hit=True)

        prompt_chars = len(system or "") + sum(len(m.content) for m in messages)
        price = self._check_budget(provider, prompt_chars, max_tokens)
        client = factory.build_llm(provider.spec, provider.api_key, provider.base_url)
        started = time.monotonic()
        try:
            result: LLMResult = client.generate(request)
        except (JobError, RetryableJobError) as exc:
            self._record_failure(provider, "llm", operation, exc, started)
            raise
        cost = self._cost(provider, result.usage, price) if result.usage_reported else None
        self._record(
            provider,
            "llm",
            operation,
            result.model,
            usage=result.usage,
            cost=cost,
            latency=started,
            request_id=result.request_id,
        )
        if result.refused:
            raise ProviderOutputError("The model declined this request.")
        if result.truncated and output is not None:
            raise ProviderOutputError("The response was cut off at the output token limit.")
        parsed = _parse(result, output)
        if key:
            self._cache_put(key, provider, result)
        return Generation(result, parsed, cost, cache_hit=False)

    def embed(
        self,
        *,
        operation: str,
        texts: list[str],
        purpose: Literal["document", "query"] = "document",
        dimensions: int | None = None,
        timeout: float | None = None,
    ) -> Embedding:
        self._require_enabled()
        provider = self.resolve("embedding")
        price = self._check_budget(provider, sum(len(t) for t in texts), 0)
        client = factory.build_embedder(provider.spec, provider.api_key, provider.base_url, timeout)
        request = EmbeddingRequest(
            model=provider.model, texts=tuple(texts), purpose=purpose, dimensions=dimensions
        )
        started = time.monotonic()
        try:
            result: EmbeddingResult = client.embed(request)
        except (JobError, RetryableJobError) as exc:
            self._record_failure(provider, "embedding", operation, exc, started)
            raise
        usage = (result.usage,) if result.usage else ()
        cost = self._cost(provider, usage, price) if result.usage else None
        self._record(
            provider,
            "embedding",
            operation,
            result.model,
            usage=usage,
            cost=cost,
            latency=started,
            request_id=result.request_id,
        )
        return Embedding(result, cost)

    def transcribe(
        self,
        *,
        operation: str,
        audio_url: str,
        duration_seconds: float,
        language: str | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> Transcription:
        """Transcribe audio the provider fetches from `audio_url` (a short-lived signed URL)."""
        self._require_enabled()
        provider = self.resolve("transcription")
        price = self._check_budget(provider, 0, 0)
        if price is None or not provider.spec.local:
            # Only local transcription exists so far; a cloud adapter must add per-minute pricing.
            raise ProviderNotConfiguredError(f"{provider.spec.name} can't be priced for audio.")
        client = factory.build_transcriber(provider.spec)
        request = TranscriptionRequest(
            audio_url=audio_url, model=provider.model, language=language, diarize=True
        )
        started = time.monotonic()
        try:
            result: TranscriptionResult = client.transcribe(request, on_progress)
        except (JobError, RetryableJobError) as exc:
            self._record_failure(provider, "transcription", operation, exc, started)
            raise
        cost = Decimal(0)
        self._write_usage(
            UsageRecord(
                workspace_id=self.workspace_id,
                job_id=self.job_id,
                capability="transcription",
                provider=provider.spec.id,
                model=result.model[:128],
                operation=operation,
                units=Decimal(str(round(duration_seconds, 3))),
                unit_type="audio_seconds",
                cost_usd_estimate=cost,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        )
        return Transcription(result, provider, cost)

    def resolve(self, capability: Capability) -> ResolvedProvider:
        query = select(ProviderConfig).where(
            ProviderConfig.workspace_id == self.workspace_id,
            ProviderConfig.capability == capability,
        )
        if self.config_id is not None:
            query = query.where(ProviderConfig.id == self.config_id)
        else:
            query = query.where(ProviderConfig.enabled.is_(True))
        configs = self.db.scalars(
            query.order_by(ProviderConfig.is_default.desc(), ProviderConfig.created_at)
        ).all()
        if self.config_id is not None and not configs:
            raise ProviderNotConfiguredError("That provider configuration no longer exists.")
        s = get_settings()
        provider_id: str | None
        model: str | None
        if configs:
            cfg = configs[0]
            provider_id, model, config_id = cfg.provider, cfg.model, cfg.id
            base_url, encrypted = cfg.base_url, cfg.encrypted_api_key
        else:
            provider_id, model = {
                "llm": (s.default_llm_provider, s.default_llm_model),
                "embedding": (s.default_embedding_provider, s.default_embedding_model),
            }.get(capability, (None, None))
            config_id, base_url, encrypted = None, None, None
        if not provider_id or not model:
            name = {
                "llm": "language model",
                "embedding": "embedding",
                "transcription": "transcription",
            }
            raise ProviderNotConfiguredError(
                f"No {name.get(capability, capability)} provider is configured. "
                "Add one under Manage > AI providers."
            )

        spec = get_spec(provider_id)
        if capability not in spec.capabilities:
            raise ProviderNotConfiguredError(f"{spec.name} does not provide {capability}.")
        # Custom URLs only for OpenAI-compatible providers; first-party SDKs use their own.
        url = (base_url or spec.default_base_url) if spec.kind == "openai_compatible" else None
        if encrypted:
            api_key: str | None = decrypt_secret(encrypted)
        elif url == spec.default_base_url:
            api_key = os.environ.get(platform_key_env(spec.id))
        else:
            api_key = None  # never send the platform's key to a workspace-chosen URL
        sdk_credentials = spec.kind == "anthropic" and s.anthropic_use_sdk_credentials
        if api_key is None and spec.requires_api_key and not sdk_credentials:
            raise ProviderNotConfiguredError(f"No API key is configured for {spec.name}.")
        if spec.kind == "openai_compatible":
            if not url:
                raise ProviderNotConfiguredError(f"{spec.name} needs a base URL.")
            try:
                validate_base_url(url, allow_private=s.private_provider_urls_allowed)
            except UnsafeURLError as exc:
                raise ProviderNotConfiguredError(f"{spec.name}: {exc}") from None
        return ResolvedProvider(spec, model, api_key, url, config_id)

    # --- internals ---

    def _require_enabled(self) -> None:
        workspace = self.db.get(Workspace, self.workspace_id)
        if workspace is None or not workspace.ai_enabled:
            raise AIDisabledError(
                "AI features are turned off for this workspace. An owner can enable them "
                "in Settings."
            )

    def _check_budget(
        self, provider: ResolvedProvider, prompt_chars: int, max_tokens: int
    ) -> pricing.Price | None:
        price = pricing.price_for(self.db, provider.spec, provider.model)
        workspace = self.db.get(Workspace, self.workspace_id)
        budget = workspace.monthly_ai_budget_usd if workspace else None
        if budget is None:
            return price
        if price is None:
            raise BudgetExceededError(
                f"No price is configured for {provider.spec.name} {provider.model}, so spending "
                "can't be checked against the workspace's monthly AI budget. Ask an operator "
                "to set its price, or remove the budget."
            )
        spent = month_to_date_cost(self.db, self.workspace_id)
        estimate = pricing.estimate_max_cost(prompt_chars, max_tokens, price)
        if spent + estimate > budget:
            raise BudgetExceededError(
                f"This request could exceed the workspace's monthly AI budget of ${budget} "
                f"(${spent:.2f} used so far this month)."
            )
        return price

    def _cost(
        self, provider: ResolvedProvider, usage: tuple[TokenUsage, ...], price: pricing.Price | None
    ) -> Decimal | None:
        total = Decimal(0)
        for part in usage:
            part_price = (
                price
                if part.model == provider.model
                else pricing.price_for(self.db, provider.spec, part.model)
            )
            if part_price is None:
                return None
            part_cost = pricing.usage_cost(part, part_price)
            if part_cost is None:
                return None
            total += part_cost
        return total

    def _record(
        self,
        provider: ResolvedProvider,
        capability: str,
        operation: str,
        model: str,
        *,
        usage: tuple[TokenUsage, ...] = (),
        cost: Decimal | None = None,
        latency: float | None = None,
        request_id: str | None = None,
        cache_hit: bool = False,
    ) -> None:
        self._write_usage(
            UsageRecord(
                workspace_id=self.workspace_id,
                job_id=self.job_id,
                capability=capability,
                provider=provider.spec.id,
                model=model,
                operation=operation,
                input_tokens=sum(u.input_tokens for u in usage) if usage else None,
                output_tokens=sum(u.output_tokens for u in usage) if usage else None,
                cached_input_tokens=sum(u.cached_input_tokens for u in usage) if usage else None,
                cache_write_tokens=sum(u.cache_write_tokens for u in usage) if usage else None,
                cost_usd_estimate=Decimal(0) if cache_hit else cost,
                latency_ms=int((time.monotonic() - latency) * 1000) if latency else None,
                cache_hit=cache_hit,
                provider_request_id=request_id,
            )
        )

    def _record_failure(
        self,
        provider: ResolvedProvider,
        capability: str,
        operation: str,
        exc: Exception,
        started: float,
    ) -> None:
        self._write_usage(
            UsageRecord(
                workspace_id=self.workspace_id,
                job_id=self.job_id,
                capability=capability,
                provider=provider.spec.id,
                model=provider.model,
                operation=operation,
                latency_ms=int((time.monotonic() - started) * 1000),
                succeeded=False,
                error_type=type(exc).__name__,
            )
        )

    def _write_usage(self, record: UsageRecord) -> None:
        # Own transaction: spend stays recorded even if the calling job later fails.
        with get_sessionmaker()() as s:
            set_tenant(s, self.workspace_id)
            s.add(record)
            s.commit()

    def _cache_key(
        self, provider: ResolvedProvider, request: LLMRequest, prompt: Prompt | None
    ) -> str:
        material = {
            "v": 1,
            "provider": provider.spec.id,
            "base_url": provider.base_url,
            "request": request.model_dump(mode="json"),
            "prompt": prompt.ref if prompt else None,
        }
        return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()

    def _cache_get(self, key: str) -> LLMResult | None:
        row = self.db.scalar(
            select(AIResponseCache).where(
                AIResponseCache.workspace_id == self.workspace_id,
                AIResponseCache.cache_key == key,
                (AIResponseCache.expires_at.is_(None))
                | (AIResponseCache.expires_at > datetime.now(UTC)),
            )
        )
        if row is None:
            return None
        with get_sessionmaker()() as s:
            set_tenant(s, self.workspace_id)
            s.execute(
                update(AIResponseCache)
                .where(AIResponseCache.id == row.id)
                .values(hit_count=AIResponseCache.hit_count + 1)
            )
            s.commit()
        return LLMResult.model_validate(row.response)

    def _cache_put(self, key: str, provider: ResolvedProvider, result: LLMResult) -> None:
        ttl = get_settings().ai_cache_ttl_seconds
        with get_sessionmaker()() as s:
            set_tenant(s, self.workspace_id)
            existing = s.scalar(
                select(AIResponseCache).where(
                    AIResponseCache.workspace_id == self.workspace_id,
                    AIResponseCache.cache_key == key,
                )
            )
            if existing is not None:
                existing.response = result.model_dump(mode="json")
                existing.expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
            else:
                s.add(
                    AIResponseCache(
                        workspace_id=self.workspace_id,
                        cache_key=key,
                        provider=provider.spec.id,
                        model=result.model,
                        response=result.model_dump(mode="json"),
                        expires_at=datetime.now(UTC) + timedelta(seconds=ttl),
                    )
                )
            s.commit()


def month_to_date_cost(db: Session, workspace_id: uuid.UUID) -> Decimal:
    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = db.scalar(
        select(func.coalesce(func.sum(UsageRecord.cost_usd_estimate), 0)).where(
            UsageRecord.workspace_id == workspace_id,
            UsageRecord.capability.in_(AI_CAPABILITIES),
            UsageRecord.created_at >= start,
        )
    )
    return Decimal(total or 0)


def _parse[T: BaseModel](result: LLMResult, output: type[T] | None) -> T | None:
    if output is None:
        return None
    text = result.text.strip()
    if text.startswith("```"):  # tolerate a code fence from prompt-only JSON modes
        text = text.strip("`").removeprefix("json").strip()
    try:
        return output.model_validate_json(text)
    except ValidationError:
        log.warning("structured output failed validation (model %s)", result.model)
        raise ProviderOutputError(
            "The model returned output that does not match the expected format."
        ) from None

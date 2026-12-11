import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.ai.catalog import PROVIDERS, ProviderSpec, get_spec
from creatoros.ai.crypto import encrypt_secret
from creatoros.ai.gateway import month_to_date_cost
from creatoros.ai.net import UnsafeURLError, validate_base_url
from creatoros.api.common import get_owned
from creatoros.auth.deps import CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.config import get_settings
from creatoros.jobs import service as jobs
from creatoros.models import ProviderConfig, Role, Workspace

router = APIRouter(prefix="/providers", tags=["providers"])
Owner = Annotated[Principal, Depends(require_role(Role.OWNER))]
Capability = Literal["llm", "embedding", "transcription"]


class ProviderOut(BaseModel):
    id: str
    name: str
    capabilities: list[str]
    data_destination: str
    sends_data_to_third_party: bool
    requires_api_key: bool
    default_base_url: str | None
    base_url_configurable: bool
    base_url_verified: bool
    structured_output: str
    docs_url: str | None
    models: list[str]  # empty: any model ID the provider accepts


class ProviderConfigOut(BaseModel):
    id: uuid.UUID
    capability: str
    provider: str
    model: str
    label: str | None
    base_url: str | None
    has_api_key: bool  # the key itself is never returned
    is_default: bool
    enabled: bool
    created_at: datetime


class ProviderConfigCreate(BaseModel):
    capability: Capability
    provider: str = Field(max_length=64)
    model: str = Field(min_length=1, max_length=128)
    label: str | None = Field(default=None, max_length=120)
    base_url: str | None = Field(default=None, max_length=512)
    api_key: SecretStr | None = Field(default=None, max_length=1024)
    is_default: bool = True


class ProviderConfigUpdate(BaseModel):
    model: str | None = Field(default=None, min_length=1, max_length=128)
    label: str | None = Field(default=None, max_length=120)
    base_url: str | None = Field(default=None, max_length=512)
    api_key: SecretStr | None = Field(default=None, max_length=1024)
    clear_api_key: bool = False
    is_default: bool | None = None
    enabled: bool | None = None


class AISettingsOut(BaseModel):
    ai_enabled: bool
    monthly_ai_budget_usd: Decimal | None
    month_to_date_cost_usd: Decimal


class AISettingsUpdate(BaseModel):
    ai_enabled: bool | None = None
    monthly_ai_budget_usd: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )
    clear_budget: bool = False


class TestStarted(BaseModel):
    job_id: uuid.UUID


def _provider_out(spec: ProviderSpec) -> ProviderOut:
    return ProviderOut(
        id=spec.id,
        name=spec.name,
        capabilities=sorted(spec.capabilities),
        data_destination=spec.data_destination,
        sends_data_to_third_party=not spec.local,
        requires_api_key=spec.requires_api_key,
        default_base_url=spec.default_base_url,
        base_url_configurable=spec.kind == "openai_compatible",
        base_url_verified=spec.base_url_verified,
        structured_output=spec.structured_mode,
        docs_url=spec.docs_url,
        models=list(spec.models),
    )


def _check_model(spec: ProviderSpec, model: str) -> str:
    model = model.strip()
    if spec.models and model not in spec.models:
        raise _bad(f"{spec.name} accepts these models: {', '.join(spec.models)}")
    return model


def _config_out(cfg: ProviderConfig) -> ProviderConfigOut:
    return ProviderConfigOut(
        id=cfg.id,
        capability=cfg.capability,
        provider=cfg.provider,
        model=cfg.model,
        label=cfg.label,
        base_url=cfg.base_url,
        has_api_key=cfg.encrypted_api_key is not None,
        is_default=cfg.is_default,
        enabled=cfg.enabled,
        created_at=cfg.created_at,
    )


def _bad(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, detail)


def _check_base_url(spec: ProviderSpec, base_url: str | None) -> str | None:
    if base_url is None:
        if spec.kind == "openai_compatible" and spec.default_base_url is None:
            raise _bad(f"{spec.name} needs a base URL")
        return None
    if spec.kind != "openai_compatible":
        raise _bad(f"{spec.name} does not take a custom base URL")
    try:
        return validate_base_url(
            base_url.rstrip("/"), allow_private=get_settings().private_provider_urls_allowed
        )
    except UnsafeURLError as exc:
        raise _bad(str(exc)) from None


def _make_default(db: Session, cfg: ProviderConfig) -> None:
    db.execute(
        update(ProviderConfig)
        .where(
            ProviderConfig.workspace_id == cfg.workspace_id,
            ProviderConfig.capability == cfg.capability,
            ProviderConfig.id != cfg.id,
        )
        .values(is_default=False)
    )
    cfg.is_default = True


@router.get("/catalog")
def catalog(principal: CurrentPrincipal) -> list[ProviderOut]:
    return [_provider_out(spec) for spec in PROVIDERS.values()]


@router.get("/configs")
def list_configs(principal: CurrentPrincipal, db: TenantDb) -> list[ProviderConfigOut]:
    rows = db.scalars(
        select(ProviderConfig)
        .where(ProviderConfig.workspace_id == principal.workspace_id)
        .order_by(ProviderConfig.capability, ProviderConfig.created_at)
    ).all()
    return [_config_out(c) for c in rows]


@router.post("/configs", status_code=status.HTTP_201_CREATED)
def create_config(body: ProviderConfigCreate, principal: Owner, db: TenantDb) -> ProviderConfigOut:
    try:
        spec = get_spec(body.provider)
    except ValueError:
        raise _bad("Unknown provider") from None
    if body.capability not in spec.capabilities:
        raise _bad(f"{spec.name} does not provide {body.capability}")
    cfg = ProviderConfig(
        workspace_id=principal.workspace_id,
        capability=body.capability,
        provider=spec.id,
        model=_check_model(spec, body.model),
        label=body.label,
        base_url=_check_base_url(spec, body.base_url),
        encrypted_api_key=encrypt_secret(body.api_key.get_secret_value()) if body.api_key else None,
        settings={},
        is_default=False,
        enabled=True,
    )
    db.add(cfg)
    db.flush()
    if body.is_default:
        _make_default(db, cfg)
    audit.record(
        db,
        "provider_config.created",
        workspace_id=principal.workspace_id,
        actor_user_id=principal.user_id,
        target_type="provider_config",
        target_id=cfg.id,
        data={
            "provider": spec.id,
            "model": cfg.model,
            "with_key": cfg.encrypted_api_key is not None,
        },
    )
    db.commit()
    return _config_out(cfg)


@router.patch("/configs/{config_id}")
def update_config(
    config_id: uuid.UUID, body: ProviderConfigUpdate, principal: Owner, db: TenantDb
) -> ProviderConfigOut:
    cfg = get_owned(db, ProviderConfig, config_id, principal)
    spec = get_spec(cfg.provider)
    changed = body.model_dump(exclude_unset=True, exclude={"api_key"})
    if body.model is not None:
        cfg.model = _check_model(get_spec(cfg.provider), body.model)
    if "label" in body.model_fields_set:
        cfg.label = body.label
    if "base_url" in body.model_fields_set:
        cfg.base_url = _check_base_url(spec, body.base_url)
    if body.api_key is not None:
        cfg.encrypted_api_key = encrypt_secret(body.api_key.get_secret_value())
        changed["api_key"] = "replaced"
    elif body.clear_api_key:
        cfg.encrypted_api_key = None
    if body.enabled is not None:
        cfg.enabled = body.enabled
    if body.is_default is True:
        _make_default(db, cfg)
    elif body.is_default is False:
        cfg.is_default = False
    audit.record(
        db,
        "provider_config.updated",
        workspace_id=principal.workspace_id,
        actor_user_id=principal.user_id,
        target_type="provider_config",
        target_id=cfg.id,
        data={"fields": sorted(changed)},
    )
    db.commit()
    return _config_out(cfg)


@router.delete("/configs/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_config(config_id: uuid.UUID, principal: Owner, db: TenantDb) -> None:
    cfg = get_owned(db, ProviderConfig, config_id, principal)
    db.delete(cfg)
    audit.record(
        db,
        "provider_config.deleted",
        workspace_id=principal.workspace_id,
        actor_user_id=principal.user_id,
        target_type="provider_config",
        target_id=config_id,
    )
    db.commit()


@router.post("/configs/{config_id}/test", status_code=status.HTTP_202_ACCEPTED)
def test_config(config_id: uuid.UUID, principal: Owner, db: TenantDb) -> TestStarted:
    """Runs one small, billed provider call as a background job."""
    cfg = get_owned(db, ProviderConfig, config_id, principal)
    job = jobs.submit(
        db,
        workspace_id=principal.workspace_id,
        kind="ai.provider_test",
        input={"config_id": str(cfg.id), "capability": cfg.capability},
        created_by=principal.user_id,
    )
    return TestStarted(job_id=job.id)


@router.get("/settings")
def get_ai_settings(principal: CurrentPrincipal, db: TenantDb) -> AISettingsOut:
    workspace = db.get(Workspace, principal.workspace_id)
    assert workspace is not None
    return AISettingsOut(
        ai_enabled=workspace.ai_enabled,
        monthly_ai_budget_usd=workspace.monthly_ai_budget_usd,
        month_to_date_cost_usd=month_to_date_cost(db, principal.workspace_id),
    )


@router.patch("/settings")
def update_ai_settings(body: AISettingsUpdate, principal: Owner, db: TenantDb) -> AISettingsOut:
    workspace = db.get(Workspace, principal.workspace_id)
    assert workspace is not None
    if body.ai_enabled is not None:
        workspace.ai_enabled = body.ai_enabled
    if body.clear_budget:
        workspace.monthly_ai_budget_usd = None
    elif body.monthly_ai_budget_usd is not None:
        workspace.monthly_ai_budget_usd = body.monthly_ai_budget_usd
    audit.record(
        db,
        "workspace.ai_settings_updated",
        workspace_id=principal.workspace_id,
        actor_user_id=principal.user_id,
        data={
            "ai_enabled": workspace.ai_enabled,
            "monthly_ai_budget_usd": str(workspace.monthly_ai_budget_usd)
            if workspace.monthly_ai_budget_usd is not None
            else None,
        },
    )
    db.commit()
    return get_ai_settings(principal, db)

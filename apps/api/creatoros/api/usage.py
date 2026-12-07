from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import Integer, case, func, select

from creatoros.ai.gateway import AI_CAPABILITIES
from creatoros.auth.deps import CurrentPrincipal, TenantDb
from creatoros.models import UsageRecord, Workspace

router = APIRouter(prefix="/usage", tags=["usage"])


class UsageGroup(BaseModel):
    capability: str
    provider: str
    model: str | None
    calls: int
    failed_calls: int
    cache_hits: int
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    units: Decimal | None
    unit_type: str | None
    cost_usd_estimate: Decimal  # sum over calls with a known cost
    calls_with_unknown_cost: int  # successful AI calls whose price or usage was unknown


class UsageSummary(BaseModel):
    month: str
    period_start: datetime
    period_end: datetime
    groups: list[UsageGroup]
    total_cost_usd_estimate: Decimal
    calls_with_unknown_cost: int
    monthly_ai_budget_usd: Decimal | None
    note: str = (
        "Costs are estimates from the configured price table, not provider invoices. "
        "Calls with unknown prices are counted but not priced."
    )


def _month_bounds(month: str | None) -> tuple[str, datetime, datetime]:
    now = datetime.now(UTC)
    try:
        start = (
            datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)
            if month
            else now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        )
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "month must be YYYY-MM") from None
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    return start.strftime("%Y-%m"), start, end


@router.get("/summary")
def summary(
    principal: CurrentPrincipal,
    db: TenantDb,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
) -> UsageSummary:
    label, start, end = _month_bounds(month)
    u = UsageRecord
    unknown = case(
        (
            u.succeeded.is_(True)
            & u.cost_usd_estimate.is_(None)
            & u.capability.in_(AI_CAPABILITIES),
            1,
        ),
        else_=0,
    )
    rows = db.execute(
        select(
            u.capability,
            u.provider,
            u.model,
            u.unit_type,
            func.count(),
            func.sum(case((u.succeeded.is_(False), 1), else_=0)),
            func.sum(case((u.cache_hit.is_(True), 1), else_=0)),
            func.coalesce(func.sum(u.input_tokens), 0),
            func.coalesce(func.sum(u.output_tokens), 0),
            func.coalesce(func.sum(u.cached_input_tokens), 0),
            func.sum(u.units),
            func.coalesce(func.sum(u.cost_usd_estimate), 0),
            func.sum(unknown.cast(Integer)),
        )
        .where(u.workspace_id == principal.workspace_id, u.created_at >= start, u.created_at < end)
        .group_by(u.capability, u.provider, u.model, u.unit_type)
        .order_by(u.capability, u.provider, u.model)
    ).all()
    groups = [
        UsageGroup(
            capability=r[0],
            provider=r[1],
            model=r[2],
            unit_type=r[3],
            calls=r[4],
            failed_calls=r[5] or 0,
            cache_hits=r[6] or 0,
            input_tokens=r[7],
            output_tokens=r[8],
            cached_input_tokens=r[9],
            units=r[10],
            cost_usd_estimate=Decimal(r[11]),
            calls_with_unknown_cost=r[12] or 0,
        )
        for r in rows
    ]
    workspace = db.get(Workspace, principal.workspace_id)
    return UsageSummary(
        month=label,
        period_start=start,
        period_end=end,
        groups=groups,
        total_cost_usd_estimate=sum((g.cost_usd_estimate for g in groups), Decimal(0)),
        calls_with_unknown_cost=sum(g.calls_with_unknown_cost for g in groups),
        monthly_ai_budget_usd=workspace.monthly_ai_budget_usd if workspace else None,
    )

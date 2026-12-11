from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.models import Provenance
from creatoros.profiles import catalogue, service

router = APIRouter(prefix="/profiles", tags=["profiles"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
ProfileId = Literal["creator", "brand", "audience"]


class _Out(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class AttributeOut(_Out):
    value: Any  # str for text/choice/image (a file id), list[str] for lists
    provenance: Provenance
    note: str | None
    updated_at: datetime


class FieldOut(_Out):
    key: str
    label: str
    kind: catalogue.Kind
    help: str
    max_chars: int
    max_items: int
    choices: list[str]
    attribute: AttributeOut | None


class ProfileOut(_Out):
    id: ProfileId
    name: str
    help: str
    fields: list[FieldOut]


class ProfilesOut(_Out):
    profiles: list[ProfileOut]


class AttributeIn(BaseModel):
    value: str | list[str]
    provenance: Provenance = Provenance.USER_PROVIDED
    note: str | None = Field(default=None, max_length=300)


class ProfileUpdate(BaseModel):
    profile: ProfileId
    # key -> new value, or null to clear it
    attributes: dict[str, AttributeIn | None] = Field(min_length=1, max_length=20)


def _profiles(db: TenantDb, principal: Principal) -> ProfilesOut:
    rows = service.attributes(db, principal.workspace_id)
    return ProfilesOut(
        profiles=[
            ProfileOut(
                id=p.id,
                name=p.name,
                help=p.help,
                fields=[
                    FieldOut(
                        key=f.key,
                        label=f.label,
                        kind=f.kind,
                        help=f.help,
                        max_chars=f.max_chars,
                        max_items=f.max_items,
                        choices=list(f.choices),
                        attribute=AttributeOut.model_validate(row, from_attributes=True)
                        if (row := rows.get((p.id, f.key)))
                        else None,
                    )
                    for f in p.fields
                ],
            )
            for p in catalogue.PROFILES
        ]
    )


@router.get("")
def get_profiles(principal: CurrentPrincipal, db: TenantDb) -> ProfilesOut:
    """The workspace's creator, brand and audience profiles, each value with its provenance."""
    return _profiles(db, principal)


@router.put("")
def update_profile(body: ProfileUpdate, principal: Writer, db: TenantDb) -> ProfilesOut:
    """Set or clear fields of one profile. People may mark values as their own statement
    (`user_provided`) or as a guess (`hypothesis`); `observed` and `measured` come only from
    computed data."""
    changes = {
        k: (a.value, a.provenance, a.note) if a is not None else None
        for k, a in body.attributes.items()
    }
    try:
        service.update(db, principal.workspace_id, principal.user_id, body.profile, changes)
    except service.NotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except service.ProfileError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return _profiles(db, principal)

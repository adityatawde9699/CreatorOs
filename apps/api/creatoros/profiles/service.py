import uuid
from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.models import FilePurpose, FileStatus, ProfileAttribute, Provenance, StoredFile
from creatoros.profiles import catalogue

# People can state facts or mark guesses. "observed" and "measured" are only written by code
# that computed them, with the numbers in the note.
USER_PROVENANCE = {Provenance.USER_PROVIDED, Provenance.HYPOTHESIS}


class ProfileError(ValueError):
    pass


class NotFound(LookupError):
    pass


def attributes(db: Session, workspace_id: uuid.UUID) -> dict[tuple[str, str], ProfileAttribute]:
    rows = db.scalars(select(ProfileAttribute).where(ProfileAttribute.workspace_id == workspace_id))
    return {(r.profile, r.key): r for r in rows}


def _check_logo(db: Session, workspace_id: uuid.UUID, value: str) -> None:
    try:
        file_id = uuid.UUID(value)
    except ValueError:
        raise ProfileError("Logo: not a file id.") from None
    file = db.scalar(
        select(StoredFile).where(StoredFile.id == file_id, StoredFile.workspace_id == workspace_id)
    )
    if file is None:
        raise NotFound("Logo file not found.")
    if file.purpose != FilePurpose.IMAGE or file.status != FileStatus.VERIFIED:
        raise ProfileError("Logo: choose an uploaded image that has finished checking.")


def update(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    profile: str,
    changes: Mapping[str, tuple[object, Provenance, str | None] | None],
) -> None:
    """Apply a profile form: set or (with None) clear each field. All or nothing."""
    existing = attributes(db, workspace_id)
    cleaned: dict[str, tuple[object, Provenance, str | None] | None] = {}
    for key, change in changes.items():
        try:
            f = catalogue.field_of(profile, key)
        except catalogue.ValueError_ as exc:
            raise ProfileError(str(exc)) from None
        if change is None:
            cleaned[key] = None
            continue
        value, provenance, note = change
        if provenance not in USER_PROVENANCE:
            raise ProfileError(f"{f.label}: only measured data can be marked {provenance}.")
        try:
            value = catalogue.clean(f, value)
        except catalogue.ValueError_ as exc:
            raise ProfileError(str(exc)) from None
        if f.kind == "image":
            _check_logo(db, workspace_id, str(value))
        note = " ".join(note.split()) if note and note.strip() else None
        cleaned[key] = (value, provenance, note)
    for key, change in cleaned.items():
        row = existing.get((profile, key))
        if change is None:
            if row is not None:
                db.delete(row)
            continue
        value, provenance, note = change
        if row is None:
            row = ProfileAttribute(workspace_id=workspace_id, profile=profile, key=key)
            db.add(row)
        row.value, row.provenance, row.note, row.updated_by = value, provenance, note, user_id
    audit.record(
        db,
        "profile.update",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        target_type="profile",
        target_id=profile,
        data={
            "set": sorted(k for k, c in cleaned.items() if c),
            "cleared": sorted(k for k, c in cleaned.items() if c is None),
        },
    )
    db.commit()

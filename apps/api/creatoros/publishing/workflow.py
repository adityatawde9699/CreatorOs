"""The approval state machine for publishing a package, enforced here and nowhere else.

generated -> verified -> ready_for_review -> approved -> uploaded_private -> final_review
-> published. Verification is a set of checks in code; approval is a person; anything that
touches the platform waits for the YouTube connection. Editing the package after verification
sends it back to generated. Every transition is written to the audit log."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.models import (
    ContentPackage,
    MediaAsset,
    PackageSuggestion,
    Publication,
    PubState,
    Thumbnail,
)
from creatoros.packaging import limits

S = PubState
NEXT: dict[str, tuple[str, ...]] = {
    S.GENERATED: (S.VERIFIED,),
    S.VERIFIED: (S.READY_FOR_REVIEW, S.GENERATED),
    S.READY_FOR_REVIEW: (S.APPROVED, S.GENERATED),
    S.APPROVED: (S.UPLOADED_PRIVATE, S.GENERATED),
    S.UPLOADED_PRIVATE: (S.FINAL_REVIEW,),
    S.FINAL_REVIEW: (S.PUBLISHED,),
    S.FAILED: (S.GENERATED,),
    S.PUBLISHED: (),
}
# States that hold a verified package: an edit after this point invalidates them.
CHECKED = (S.VERIFIED, S.READY_FOR_REVIEW, S.APPROVED)
# Steps that act on the platform. They need the YouTube connection, which isn't built yet.
PLATFORM = (S.UPLOADED_PRIVATE, S.FINAL_REVIEW, S.PUBLISHED)


class WorkflowError(ValueError):
    pass


@dataclass(frozen=True)
class Check:
    id: str
    ok: bool
    blocking: bool
    detail: str


def package_hash(p: ContentPackage, thumb: Thumbnail | None) -> str:
    body = {
        "title": p.title,
        "description": p.description,
        "tags": p.tags,
        "chapters": p.chapters,
        "thumbnail": [str(thumb.id), thumb.updated_at.isoformat()] if thumb else None,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _misleading(db: Session, p: ContentPackage) -> bool:
    """True when the title is an AI option the code flagged as not delivered, unchanged."""
    if p.from_option is None:
        return False
    s = db.scalar(select(PackageSuggestion).where(PackageSuggestion.asset_id == p.asset_id))
    if s is None or p.from_option >= len(s.titles):
        return False
    option = s.titles[p.from_option]
    return bool(option.get("misleading")) and option.get("title") == p.title


def checks(db: Session, p: ContentPackage, duration: float) -> list[Check]:
    out: list[Check] = []
    problems = limits.text_problems(p.title, p.description, p.tags)
    out.append(
        Check(
            "limits",
            not problems,
            True,
            " ".join(problems) or "Title, description and tags are within YouTube's limits.",
        )
    )
    chapters = [limits.Chapter(float(c["start"]), str(c["title"])) for c in p.chapters]
    cp = limits.chapter_problems(chapters, duration)
    out.append(
        Check(
            "chapters",
            not cp,
            True,
            " ".join(cp) or ("Chapters follow YouTube's rules." if chapters else "No chapters."),
        )
    )
    bad = _misleading(db, p)
    out.append(
        Check(
            "delivery",
            not bad,
            True,
            "The title was flagged as not delivered by the video."
            if bad
            else "No title promise flagged.",
        )
    )
    out.append(
        Check(
            "description",
            bool(p.description.strip()),
            False,
            "Has a description." if p.description.strip() else "No description.",
        )
    )
    thumb = db.get(Thumbnail, p.thumbnail_id) if p.thumbnail_id else None
    if thumb is None:
        out.append(Check("thumbnail", False, False, "No thumbnail attached."))
    else:
        failing = [c["detail"] for c in thumb.checks if not c.get("ok")]
        out.append(
            Check(
                "thumbnail",
                not failing,
                False,
                "Thumbnail passes its checks."
                if not failing
                else "Thumbnail: " + "; ".join(failing),
            )
        )
    return out


def refresh(db: Session, pub: Publication) -> Publication:
    """If the package changed after it was verified, send it back to generated."""
    if pub.state not in CHECKED:
        return pub
    p = db.get_one(ContentPackage, pub.package_id)
    thumb = db.get(Thumbnail, p.thumbnail_id) if p.thumbnail_id else None
    if package_hash(p, thumb) != pub.verified_hash:
        old = pub.state
        pub.state, pub.verified_hash, pub.approved_by, pub.approved_at = (
            S.GENERATED,
            None,
            None,
            None,
        )
        audit.record(
            db,
            "publication.invalidated",
            workspace_id=pub.workspace_id,
            target_type="publication",
            target_id=pub.id,
            data={"from": old, "reason": "package edited after verification"},
        )
        db.commit()
    return pub


def transition(db: Session, pub: Publication, to: str, user_id: uuid.UUID) -> list[Check]:
    refresh(db, pub)
    if to not in NEXT.get(pub.state, ()):
        raise WorkflowError(
            f"Can't go from {pub.state.replace('_', ' ')} to {to.replace('_', ' ')}."
        )
    if to in PLATFORM:
        raise WorkflowError(
            "Uploading and publishing need the YouTube connection, which isn't set up yet. "
            "Nothing was uploaded."
        )
    found: list[Check] = []
    p = db.get_one(ContentPackage, pub.package_id)
    if to == S.VERIFIED:
        asset = db.get_one(MediaAsset, pub.asset_id)
        found = checks(db, p, asset.duration_seconds or 0)
        pub.checks = [c.__dict__ for c in found]
        if blocking := [c for c in found if c.blocking and not c.ok]:
            db.commit()
            raise WorkflowError("Not verified: " + " ".join(c.detail for c in blocking))
        thumb = db.get(Thumbnail, p.thumbnail_id) if p.thumbnail_id else None
        pub.verified_hash = package_hash(p, thumb)
    if to == S.APPROVED:
        pub.approved_by, pub.approved_at = user_id, datetime.now(UTC)
    if to == S.GENERATED:
        pub.verified_hash, pub.approved_by, pub.approved_at = None, None, None
    old, pub.state, pub.error = pub.state, to, None
    audit.record(
        db,
        "publication.transition",
        workspace_id=pub.workspace_id,
        actor_user_id=user_id,
        target_type="publication",
        target_id=pub.id,
        data={"from": old, "to": to},
    )
    db.commit()
    return found

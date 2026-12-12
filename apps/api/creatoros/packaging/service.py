"""Packaging for a media item: start an AI draft, and save the packages a person builds."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service as jobs
from creatoros.media import transcripts
from creatoros.media.service import MediaError
from creatoros.models import (
    ContentPackage,
    JobStatus,
    MediaAsset,
    PackageSuggestion,
    ProcessingJob,
    ProfileAttribute,
    SuggestionStatus,
    Thumbnail,
    TranscriptStatus,
)
from creatoros.packaging import limits

MAX_PACKAGES = 10  # per media item

# Profile fields that help write packaging, with how they are labelled to the model.
PROFILE_FIELDS = (
    ("creator", "niche", "Channel niche"),
    ("creator", "voice", "How the creator sounds"),
    ("creator", "topics", "Topics"),
    ("audience", "description", "Audience"),
    ("audience", "knowledge_level", "Audience's prior knowledge"),
    ("audience", "wants", "What the audience comes for"),
)


def current(db: Session, asset_id: uuid.UUID) -> PackageSuggestion | None:
    return db.scalar(select(PackageSuggestion).where(PackageSuggestion.asset_id == asset_id))


def effective(db: Session, row: PackageSuggestion) -> tuple[str, str | None]:
    if row.status in (SuggestionStatus.QUEUED, SuggestionStatus.RUNNING) and row.job_id:
        job = db.get(ProcessingJob, row.job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return SuggestionStatus.FAILED, job_messages.error_message(job, "Failed.")
        if job is not None and job.status == JobStatus.CANCELLED:
            return SuggestionStatus.FAILED, "Cancelled."
    return row.status, row.error


def profile_lines(db: Session, workspace_id: uuid.UUID) -> tuple[str, str]:
    """(profile block for the draft prompt, audience line for the rubric). Guesses are marked."""
    rows = {
        (r.profile, r.key): r
        for r in db.scalars(
            select(ProfileAttribute).where(ProfileAttribute.workspace_id == workspace_id)
        )
    }
    lines: list[str] = []
    audience: list[str] = []
    for profile, key, label in PROFILE_FIELDS:
        r = rows.get((profile, key))
        if r is None:
            continue
        value = ", ".join(r.value) if isinstance(r.value, list) else str(r.value)
        line = f"- {label}: {value}" + (" (guess)" if r.provenance == "hypothesis" else "")
        lines.append(line)
        if profile == "audience":
            audience.append(line[2:])
    return ("\n".join(lines) or "(no profile yet)"), ("; ".join(audience) or "not described")


def start(db: Session, asset: MediaAsset, user_id: uuid.UUID) -> PackageSuggestion:
    t = transcripts.current(db, asset.id)
    if t is None or transcripts.effective(db, t)[0] != TranscriptStatus.READY:
        raise MediaError("Transcribe the media item first: packaging is written from its words.")
    row = current(db, asset.id)
    if row is not None and effective(db, row)[0] in (
        SuggestionStatus.QUEUED,
        SuggestionStatus.RUNNING,
    ):
        raise MediaError("A packaging draft is already being written.")
    if row is None:
        row = PackageSuggestion(workspace_id=asset.workspace_id, asset_id=asset.id)
        db.add(row)
    row.created_by, row.status, row.error, row.finished_at = (
        user_id,
        SuggestionStatus.QUEUED,
        None,
        None,
    )
    db.flush()
    audit.record(
        db,
        "media.package_suggest_requested",
        workspace_id=asset.workspace_id,
        actor_user_id=user_id,
        target_type="media_asset",
        target_id=asset.id,
    )
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=asset.workspace_id,
        kind="media.package_suggest",
        input={"suggestion_id": str(row.id)},
        created_by=user_id,
    )
    row.job_id = job.id
    db.commit()
    return row


# ---------- packages ----------


def packages(db: Session, asset_id: uuid.UUID) -> list[ContentPackage]:
    return list(
        db.scalars(
            select(ContentPackage)
            .where(ContentPackage.asset_id == asset_id)
            .order_by(ContentPackage.created_at)
        )
    )


def chapters_of(raw: Sequence[dict[str, object]]) -> list[limits.Chapter]:
    return [limits.Chapter(float(c["start"]), str(c["title"])) for c in raw]  # type: ignore[arg-type]


def _validate(
    title: str,
    description: str,
    tags: Sequence[str],
    chapters: Sequence[limits.Chapter],
    duration: float,
) -> list[str]:
    """Hard limits refuse the save; chapter problems are returned as warnings."""
    if problems := limits.text_problems(title, description, tags):
        raise MediaError(" ".join(problems))
    return limits.chapter_problems(chapters, duration)


def save(
    db: Session,
    asset: MediaAsset,
    user_id: uuid.UUID,
    *,
    package: ContentPackage | None,
    name: str,
    title: str,
    description: str,
    tags: Sequence[str],
    chapters: Sequence[limits.Chapter],
    from_option: int | None = None,
    thumbnail_id: uuid.UUID | None = None,
) -> tuple[ContentPackage, list[str]]:
    title = " ".join(title.split())
    tags = [" ".join(t.split()) for t in tags if t.strip()]
    chapters = sorted(chapters, key=lambda c: c.start)
    warnings = _validate(title, description, tags, chapters, asset.duration_seconds or 0)
    if package is None:
        if len(packages(db, asset.id)) >= MAX_PACKAGES:
            raise MediaError(f"At most {MAX_PACKAGES} packages per media item.")
        package = ContentPackage(
            workspace_id=asset.workspace_id,
            asset_id=asset.id,
            created_by=user_id,
            from_option=from_option,
        )
        db.add(package)
    package.name, package.title, package.description = name.strip()[:80], title, description
    if thumbnail_id is not None:
        thumb = db.get(Thumbnail, thumbnail_id)
        if thumb is None or thumb.asset_id != asset.id:
            raise LookupError("Thumbnail not found.")
    package.thumbnail_id = thumbnail_id
    package.tags = list(tags)
    package.chapters = [{"start": round(c.start, 2), "title": c.title.strip()} for c in chapters]
    db.flush()
    audit.record(
        db,
        "media.package_saved",
        workspace_id=asset.workspace_id,
        actor_user_id=user_id,
        target_type="content_package",
        target_id=package.id,
    )
    db.commit()
    return package, warnings


def choose(db: Session, package: ContentPackage, user_id: uuid.UUID) -> None:
    for p in packages(db, package.asset_id):
        p.chosen = p.id == package.id
    audit.record(
        db,
        "media.package_chosen",
        workspace_id=package.workspace_id,
        actor_user_id=user_id,
        target_type="content_package",
        target_id=package.id,
    )
    db.commit()


def remove(db: Session, package: ContentPackage, user_id: uuid.UUID) -> None:
    audit.record(
        db,
        "media.package_removed",
        workspace_id=package.workspace_id,
        actor_user_id=user_id,
        target_type="content_package",
        target_id=package.id,
    )
    db.delete(package)
    db.commit()

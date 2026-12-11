"""Video labels for category comparisons: topic and format (set by a person, or suggested by
a model from the title only), and a length bucket computed from the duration."""

import uuid

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.jobs import service as jobs
from creatoros.models import Channel, JobStatus, ProcessingJob, ProfileAttribute, Video
from creatoros.prompts import Prompt, load_prompt

FORMATS = (
    "Tutorial",
    "Explainer",
    "Review",
    "News",
    "List",
    "Interview",
    "Vlog",
    "Story",
    "Reaction",
    "Other",
)
TOPIC_CHARS = 60
BATCH = 25  # titles per model call
MAX_OUTPUT_TOKENS = 2000
PROMPT_NAME, PROMPT_VERSION = "video_labels", "v2"

# Upper bounds in seconds, in order; a video's bucket is the first it fits under.
LENGTHS: tuple[tuple[float, str], ...] = (
    (60, "Under 1 min"),
    (300, "1-5 min"),
    (600, "5-10 min"),
    (1200, "10-20 min"),
    (float("inf"), "20 min or more"),
)


class LabelError(ValueError):
    pass


def length_bucket(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    return next(name for bound, name in LENGTHS if seconds < bound)


def prompt() -> Prompt:
    return load_prompt(PROMPT_NAME, PROMPT_VERSION)


class Suggestion(BaseModel):
    n: int
    topic: str | None = Field(default=None, max_length=200)
    format: str = Field(max_length=60)


class Suggestions(BaseModel):
    labels: list[Suggestion] = Field(max_length=BATCH * 2)


def clean_topic(text: str, known: list[str]) -> str | None:
    t = " ".join(text.split()).strip(" .#\"'")
    if not t or len(t) > TOPIC_CHARS or len(t.split()) > 4:
        return None
    for k in known:  # reuse the existing spelling
        if k.casefold() == t.casefold():
            return k
    return t[0].upper() + t[1:]


def known_topics(db: Session, channel: Channel) -> list[str]:
    """The creator's stated topics first, then topics already on the channel's videos."""
    out: list[str] = []
    attr = db.scalar(
        select(ProfileAttribute).where(
            ProfileAttribute.workspace_id == channel.workspace_id,
            ProfileAttribute.profile == "creator",
            ProfileAttribute.key == "topics",
        )
    )
    if attr is not None and isinstance(attr.value, list):
        out += [str(t) for t in attr.value]
    used = db.scalars(
        select(Video.topic).where(Video.channel_id == channel.id, Video.topic.is_not(None))
    )
    for t in used:
        if t and t.casefold() not in {o.casefold() for o in out}:
            out.append(t)
    return out[:40]


def unlabelled(db: Session, channel_id: uuid.UUID) -> list[Video]:
    """Videos with a title and a missing topic or format. Labels a person set are never
    replaced; AI labels are only filled where empty."""
    return list(
        db.scalars(
            select(Video)
            .where(
                Video.channel_id == channel_id,
                Video.title.is_not(None),
                (Video.topic.is_(None)) | (Video.format.is_(None)),
            )
            .order_by(Video.published_at.desc().nulls_last(), Video.id)
        )
    )


def running(db: Session, channel: Channel) -> ProcessingJob | None:
    if channel.label_job_id is None:
        return None
    job = db.get(ProcessingJob, channel.label_job_id)
    if job is None or job.status not in (JobStatus.QUEUED, JobStatus.RUNNING):
        return None
    return job


def start(db: Session, channel: Channel, user_id: uuid.UUID) -> ProcessingJob:
    if running(db, channel) is not None:
        raise LabelError("Labels are already being suggested.")
    if not unlabelled(db, channel.id):
        raise LabelError("Every video with a title already has a topic and a format.")
    audit.record(
        db,
        "channel.labels_requested",
        workspace_id=channel.workspace_id,
        actor_user_id=user_id,
        target_type="channel",
        target_id=channel.id,
    )
    job = jobs.submit(
        db,
        workspace_id=channel.workspace_id,
        kind="channel.labels",
        input={"channel_id": str(channel.id)},
        created_by=user_id,
    )
    channel.label_job_id = job.id
    db.commit()
    return job


_UNSET = object()


def edit(
    db: Session, video: Video, user_id: uuid.UUID, topic: object = _UNSET, fmt: object = _UNSET
) -> Video:
    """A person's labels. None clears a label (it can then be suggested again)."""
    if topic is not _UNSET:
        if topic is None:
            video.topic, video.topic_source = None, None
        else:
            channel = db.get_one(Channel, video.channel_id)
            t = clean_topic(str(topic), known_topics(db, channel))
            if t is None:
                raise LabelError(f"A topic is 1 to 4 words, at most {TOPIC_CHARS} characters.")
            video.topic, video.topic_source = t, "user"
    if fmt is not _UNSET:
        if fmt is None:
            video.format, video.format_source = None, None
        elif fmt not in FORMATS:
            raise LabelError(f"Format must be one of {', '.join(FORMATS)}.")
        else:
            video.format, video.format_source = str(fmt), "user"
    audit.record(
        db,
        "channel.video_labels_edited",
        workspace_id=video.workspace_id,
        actor_user_id=user_id,
        target_type="channel_video",
        target_id=video.id,
        data={"topic": video.topic, "format": video.format},
    )
    db.commit()
    return video

"""Suggest a topic and format for each unlabelled video, from its title only."""

import uuid
from typing import Any

from creatoros.ai.errors import AIDisabledError, BudgetExceededError, ProviderNotConfiguredError
from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.channels import labels
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.models import Channel, Video


@job_handler("channel.labels", queue="ai", max_retries=2, soft_time_limit_seconds=1800)
def suggest_labels(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    channel = ctx.db.get(Channel, uuid.UUID(params["channel_id"]))
    if channel is None:
        raise JobError("The channel no longer exists.")
    todo = labels.unlabelled(ctx.db, channel.id)
    gateway = AIGateway(ctx.db, channel.workspace_id, job_id=ctx.job_id)
    p = labels.prompt()
    labelled = topics = 0
    try:
        provider = gateway.resolve("llm")
        for start in range(0, len(todo), labels.BATCH):
            ctx.check_cancelled()
            ctx.progress(
                start / max(1, len(todo)),
                f"labelling videos {start + 1}-"
                f"{min(len(todo), start + labels.BATCH)} of {len(todo)}",
            )
            batch = todo[start : start + labels.BATCH]
            known = labels.known_topics(ctx.db, channel)
            system = p.render(
                topics=", ".join(known) if known else "(none yet)",
                formats=", ".join(labels.FORMATS),
            )
            listing = "\n".join(f"{i}. {v.title}" for i, v in enumerate(batch, 1))
            done = gateway.generate(
                operation="channel.video_labels",
                system=system,
                prompt=p,
                messages=[ChatMessage(role="user", content=f"<titles>\n{listing}\n</titles>")],
                output=labels.Suggestions,
                max_tokens=labels.MAX_OUTPUT_TOKENS,
                temperature=0.0,
                cache=True,
            )
            assert done.parsed is not None
            for s in done.parsed.labels:
                if not 1 <= s.n <= len(batch):
                    continue  # a number we didn't send: ignore
                video = ctx.db.get_one(Video, batch[s.n - 1].id)
                changed = False
                if video.topic is None and s.topic:
                    t = labels.clean_topic(s.topic, known)
                    if t is not None:
                        video.topic, video.topic_source, changed = t, "ai", True
                        topics += 1
                        if t not in known:
                            known.append(t)
                if video.format is None and s.format in labels.FORMATS:
                    video.format, video.format_source, changed = s.format, "ai", True
                if changed:
                    video.labels_model = f"{provider.spec.id}:{provider.model}"[:120]
                    labelled += 1
            ctx.db.commit()
    except (AIDisabledError, ProviderNotConfiguredError, BudgetExceededError) as exc:
        raise JobError(str(exc)) from None
    return {"videos": len(todo), "labelled": labelled, "topics": topics}

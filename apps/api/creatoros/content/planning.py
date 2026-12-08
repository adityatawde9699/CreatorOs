"""Plan an outline from the project's claim set. The model proposes; code keeps only claim
numbers that exist and drops sections left without claims, recording each correction."""

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.models.claims import ExtractedClaim
from creatoros.models.content import ContentProject
from creatoros.prompts import Prompt, load_prompt

MAX_SECTIONS = 12


class PlannedSection(BaseModel):
    heading: str
    purpose: str
    claims: list[int]


class PlanDraft(BaseModel):
    sections: list[PlannedSection]


def prompt() -> Prompt:
    return load_prompt("content_plan", "v1")


def claim_line(number: int, claim: ExtractedClaim) -> str:
    """How a claim is shown to the planner and the writer: statement, qualifiers, value."""
    extras = [f"{k}: {v}" for k, v in claim.qualifiers.items()]
    if claim.value:
        extras.append(f"value: {claim.value}{' ' + claim.unit if claim.unit else ''}")
    tail = f" ({'; '.join(extras)})" if extras else ""
    return f"C{number} [{claim.claim_type}] {claim.statement}{tail}"


def render(project: ContentProject, claims: dict[int, ExtractedClaim]) -> str:
    lines = [
        f"Title: {project.title}",
        f"Brief: {project.brief or '(none given)'}",
        f"Audience: {project.audience}",
        "",
        "Claims:",
        *(claim_line(n, c) for n, c in sorted(claims.items())),
    ]
    return "\n".join(lines)


@dataclass
class Validated:
    outline: list[dict[str, Any]]
    problems: list[str]


def validate(draft: list[PlannedSection], known: set[int]) -> Validated:
    outline: list[dict[str, Any]] = []
    problems: list[str] = []
    for section in draft[:MAX_SECTIONS]:
        heading = " ".join(section.heading.split())[:200]
        unknown = [n for n in section.claims if n not in known]
        if unknown:
            problems.append(
                f"Removed unknown claim numbers from “{heading}”: "
                + ", ".join(f"C{n}" for n in unknown)
            )
        kept = list(dict.fromkeys(n for n in section.claims if n in known))
        if not kept:
            problems.append(f"Dropped section “{heading}”: it had no valid claims.")
            continue
        outline.append({"heading": heading, "purpose": section.purpose.strip(), "claims": kept})
    if len(draft) > MAX_SECTIONS:
        problems.append(f"Kept the first {MAX_SECTIONS} of {len(draft)} sections.")
    return Validated(outline, problems)


def draft_plan(
    gateway: AIGateway, project: ContentProject, claims: dict[int, ExtractedClaim]
) -> Validated:
    p = prompt()
    generation = gateway.generate(
        operation="content.plan",
        system=p.text,
        prompt=p,
        messages=[ChatMessage(role="user", content=render(project, claims))],
        output=PlanDraft,
        max_tokens=4000,
        cache=True,
    )
    assert generation.parsed is not None
    return validate(generation.parsed.sections, set(claims))

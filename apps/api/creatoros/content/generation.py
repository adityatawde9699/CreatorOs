"""Write one format from a plan. The writer sees only the planned claims (by section), never
the raw source, and its citations and numbers are checked by code afterwards."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel

from creatoros.ai.gateway import AIGateway, Generation
from creatoros.ai.types import ChatMessage
from creatoros.claims import numbers
from creatoros.content import citations, formats
from creatoros.content.planning import claim_line
from creatoros.models.claims import ExtractedClaim
from creatoros.models.content import ContentProject
from creatoros.prompts import Prompt, load_prompt

LANGUAGES = {"en": "English"}  # extend as languages are tested


def prompt() -> Prompt:
    return load_prompt("content_generation", "v1")


def system_text(project: ContentProject, format_id: str) -> str:
    fmt = formats.spec(format_id)
    return prompt().render(
        language=LANGUAGES.get(project.language, project.language),
        audience=project.audience,
        tone=project.tone,
        complexity=project.complexity,
        format_name=fmt.name,
        format_structure=fmt.structure,
        min_words=str(fmt.words[0]),
        max_words=str(fmt.words[1]),
    )


def render(
    project: ContentProject, outline: list[dict[str, Any]], claims: dict[int, ExtractedClaim]
) -> str:
    parts = [f"Title: {project.title}", f"Brief: {project.brief or '(none given)'}", "", "Plan:"]
    for i, section in enumerate(outline, start=1):
        parts.append(f"\n## {i}. {section['heading']}\nPurpose: {section['purpose']}\nClaims:")
        parts += [f"- {claim_line(n, claims[n])}" for n in section["claims"] if n in claims]
    return "\n".join(parts)


def claim_refs(
    outline: list[dict[str, Any]], claims: dict[int, ExtractedClaim]
) -> dict[int, citations.ClaimRef]:
    sections: dict[int, set[int]] = {}
    for i, section in enumerate(outline):
        for n in section["claims"]:
            sections.setdefault(n, set()).add(i)
    return {
        n: citations.ClaimRef(
            number=n,
            claim_id=str(c.id),
            values=frozenset(_values(c)),
            sections=frozenset(sections[n]),
        )
        for n, c in claims.items()
        if n in sections  # only planned claims may be cited
    }


def _values(claim: ExtractedClaim) -> list[Decimal]:
    found = [n.value for n in numbers.extract(claim.statement)]
    found += [Decimal(str(n["value"])) for n in claim.numbers if _is_number(n.get("value"))]
    return found


def _is_number(value: object) -> bool:
    try:
        Decimal(str(value))
    except (InvalidOperation, ValueError):
        return False
    return value is not None


@dataclass
class Written:
    body: str
    report: citations.Report


def write(
    gateway: AIGateway,
    project: ContentProject,
    format_id: str,
    outline: list[dict[str, Any]],
    claims: dict[int, ExtractedClaim],
) -> Written:
    p = prompt()
    fmt = formats.spec(format_id)
    generation: Generation[BaseModel] = gateway.generate(
        operation=f"content.generate.{format_id}",
        system=system_text(project, format_id),
        prompt=p,
        messages=[ChatMessage(role="user", content=render(project, outline, claims))],
        max_tokens=min(16000, fmt.words[1] * 3 + 500),
        cache=True,
    )
    body = generation.result.text.strip()
    headings = [s["heading"] for s in outline]
    report = citations.check(body, claim_refs(outline, claims), headings)
    if generation.result.truncated:
        report.problems.insert(0, {"kind": "truncated", "at": len(body)})
    return Written(body, report)

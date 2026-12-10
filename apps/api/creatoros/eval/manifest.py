"""The eval dataset: papers with an open licence and key findings written by a person.

A manifest is JSON:

    {"name": "pilot", "papers": [{"id": "attention", "title": "...", "file": "attention.pdf",
      "url": "https://arxiv.org/abs/1706.03762", "licence": "CC-BY-4.0", "domain": "nlp",
      "brief": "...", "key_findings": ["...", "..."]}]}

`file` is relative to the manifest. Only openly licensed papers are accepted, so outputs and
excerpts can be shared in the report.
"""

import json
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

OPEN_LICENCES = ("CC-BY-4.0", "CC-BY-3.0", "CC-BY-2.0", "CC-BY-SA-4.0", "CC0-1.0")


class Paper(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    title: str = Field(min_length=1, max_length=300)
    file: str
    url: str
    licence: str
    domain: str = Field(min_length=1, max_length=64)
    brief: str = Field(default="", max_length=2000)
    key_findings: list[str] = Field(min_length=1, max_length=30)

    @field_validator("licence")
    @classmethod
    def _open(cls, v: str) -> str:
        if v not in OPEN_LICENCES:
            raise ValueError(f"licence must be one of {', '.join(OPEN_LICENCES)}")
        return v


class Manifest(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    papers: list[Paper] = Field(min_length=1)


def load(path: Path) -> tuple[Manifest, Path]:
    """The manifest and the folder its files are relative to. Checks every file exists."""
    manifest = Manifest.model_validate(json.loads(path.read_text()))
    root = path.parent
    ids = [p.id for p in manifest.papers]
    if len(set(ids)) != len(ids):
        raise ValueError("paper ids must be unique")
    missing = [p.file for p in manifest.papers if not (root / p.file).is_file()]
    if missing:
        raise ValueError(f"files not found next to the manifest: {', '.join(missing)}")
    return manifest, root

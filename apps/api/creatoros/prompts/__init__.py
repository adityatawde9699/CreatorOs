"""Versioned prompt files: creatoros/prompts/<name>/<version>.md.

Every generated artifact and cache entry records the prompt name, version and content hash,
so outputs are reproducible and evaluations compare like with like. Variables use
`$name` (string.Template), which leaves JSON braces in prompts alone.
"""

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from string import Template

_ROOT = Path(__file__).parent


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    text: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}:{self.sha256[:12]}"

    def render(self, **variables: str) -> str:
        return Template(self.text).substitute(variables)


@lru_cache
def load_prompt(name: str, version: str) -> Prompt:
    if not name.replace("_", "").isalnum() or not version.replace("_", "").isalnum():
        raise ValueError("invalid prompt name or version")
    path = _ROOT / name / f"{version}.md"
    return Prompt(name, version, path.read_text(encoding="utf-8"))

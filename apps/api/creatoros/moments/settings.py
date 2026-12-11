"""What a user can tune about moment detection. Stored with each run, so its results can be
explained and reproduced."""

from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

# Signals that are scored. Laughter/applause and pitch are listed in the run as not available
# until an audio event classifier with a suitable licence is added (see DECISIONS.md).
SIGNALS = ("content", "qa", "emphasis", "energy", "topic", "keywords")
NOT_BUILT = {
    "laughter": "Laughter and applause aren't detected yet (needs an audio event classifier).",
}


class Weights(BaseModel):
    content: float = Field(default=0.35, ge=0, le=1)
    qa: float = Field(default=0.15, ge=0, le=1)
    emphasis: float = Field(default=0.10, ge=0, le=1)
    energy: float = Field(default=0.10, ge=0, le=1)
    topic: float = Field(default=0.10, ge=0, le=1)
    keywords: float = Field(default=0.20, ge=0, le=1)


class DetectionSettings(BaseModel):
    min_seconds: float = Field(default=15, ge=5, le=300)
    max_seconds: float = Field(default=60, ge=10, le=600)
    max_moments: int = Field(default=15, ge=1, le=50)
    # Loudness above the speaker's recent level that counts as a full-strength spike. The
    # live-clipping rule of thumb is +13 dB; prerecorded speech is usually more even.
    energy_threshold_db: float = Field(default=13, ge=3, le=30)
    # A loud reaction needs its setup: a spike only counts this long after the clip starts.
    setup_seconds: float = Field(default=3, ge=0, le=15)
    keywords: list[str] = Field(default_factory=list, max_length=20)
    use_ai: bool = True  # rank content with the language model and find topic changes
    weights: Weights = Field(default_factory=Weights)

    @field_validator("keywords")
    @classmethod
    def _clean(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for k in value:
            k = " ".join(k.split())
            if len(k) > 60:
                raise ValueError("A keyword can be at most 60 characters.")
            if k and k.lower() not in (o.lower() for o in out):
                out.append(k)
        return out

    @model_validator(mode="after")
    def _span(self) -> Self:
        if self.max_seconds < self.min_seconds + 5:
            raise ValueError("The longest clip must be at least 5 s longer than the shortest.")
        if not any(self.weights.model_dump().values()):
            raise ValueError("At least one signal needs a weight above zero.")
        return self

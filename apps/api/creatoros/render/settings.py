"""What a render looks like: template, layout and captions. Stored with each render."""

from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

Template = Literal["face", "center", "blur", "split", "audio"]
VIDEO_TEMPLATES = ("face", "center", "blur", "split")
TEMPLATE_NAMES = {
    "face": "Follow the speaker's face (talking head)",
    "center": "Centre crop",
    "blur": "Whole frame on a blurred fill",
    "split": "Two areas stacked (gameplay + facecam, screen + face)",
    "audio": "Waveform on a plain background (audio only)",
}


class Rect(BaseModel):
    """An area of the source frame, as fractions of its width and height."""

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def _inside(self) -> Self:
        if self.x + self.w > 1.0001 or self.y + self.h > 1.0001:
            raise ValueError("The area must stay inside the frame.")
        return self


class RenderSettings(BaseModel):
    template: Template = "center"
    focus_x: float = Field(default=0.5, ge=0, le=1)  # centre crop: 0 left edge, 1 right edge
    top: Rect = Field(default_factory=lambda: Rect(x=0, y=0, w=1, h=1))  # split: upper area
    bottom: Rect = Field(default_factory=lambda: Rect(x=0.7, y=0.7, w=0.3, h=0.3))
    top_share: float = Field(default=0.5, ge=0.3, le=0.7)  # split: height given to the top
    captions: bool = True
    caption_position: Literal["lower", "center"] = "lower"
    background: str = Field(default="#101418", pattern=r"^#[0-9a-fA-F]{6}$")  # audio template

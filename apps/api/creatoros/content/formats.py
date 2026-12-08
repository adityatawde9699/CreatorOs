"""What each output format is: length target and structure, given to the generator as text.

Lengths are targets for the writer, not checks: the word count is computed and shown, never
enforced by trimming the model's text.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class FormatSpec:
    id: str
    name: str
    words: tuple[int, int]  # target range
    structure: str


SPECS: dict[str, FormatSpec] = {
    s.id: s
    for s in (
        FormatSpec(
            "article",
            "Article",
            (900, 1500),
            "A titled article in Markdown: a short introduction, one `##` section per plan "
            "section in order, and a brief conclusion. Paragraphs, not bullet lists.",
        ),
        FormatSpec(
            "youtube_script",
            "YouTube script",
            (900, 1400),
            "A spoken script for an 6-10 minute video: a hook in the first two sentences, "
            "one part per plan section, transitions between parts, and a closing line. Mark "
            "parts with `##` headings. Write for the ear: short sentences, no tables.",
        ),
        FormatSpec(
            "shorts_script",
            "Shorts / Reels script",
            (90, 160),
            "A spoken script for a vertical video under 60 seconds: one hook line, the two or "
            "three most striking planned claims, one closing line. No headings.",
        ),
        FormatSpec(
            "linkedin_post",
            "LinkedIn post",
            (150, 300),
            "A LinkedIn post: a first line that earns the click, short paragraphs, at most "
            "three short bullets, and a closing question or takeaway. No hashtag spam (at most "
            "three).",
        ),
        FormatSpec(
            "instagram_caption",
            "Instagram caption",
            (60, 150),
            "An Instagram caption: a strong first line, two or three short paragraphs, and at "
            "most five relevant hashtags at the end.",
        ),
        FormatSpec(
            "podcast_script",
            "Podcast script",
            (1200, 2000),
            "A single-host podcast script: a cold open, an introduction of the topic, one "
            "segment per plan section with `##` headings, and an outro. Conversational.",
        ),
        FormatSpec(
            "presentation_outline",
            "Presentation outline",
            (250, 600),
            "A slide-by-slide outline in Markdown: `## Slide N: title` then 2-4 bullets per "
            "slide, one or more slides per plan section, a title slide and a summary slide.",
        ),
    )
}


def spec(format_id: str) -> FormatSpec:
    return SPECS[format_id]
